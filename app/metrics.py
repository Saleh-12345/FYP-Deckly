"""Run metrics use provider usage counts and include every network attempt."""
import hashlib
import json
import math
import os
import tempfile
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

USD_TO_PKR = 275


def paid_openrouter_cost(requests):
    attempts = [request for request in requests if request.get("provider") == "openrouter_paid"]
    if not attempts:
        return {}
    charged = [request["cost_usd"] for request in attempts if request.get("cost_usd") is not None]
    missing = len(attempts) - len(charged)
    usd = sum(charged) if charged else None
    return {"paid_openrouter_cost_usd": usd, "paid_openrouter_cost_pkr": usd * USD_TO_PKR if usd is not None else None,
            "paid_openrouter_attempts_without_cost": missing}


def _paid_attempt_key(attempt):
    return attempt.get("started_at"), attempt.get("prompt_bytes")


def record_paid_attempt(directory, attempt):
    """Persist a provider receipt before its enclosing run finishes."""
    key = hashlib.sha256(repr(_paid_attempt_key(attempt)).encode()).hexdigest()
    directory = Path(directory) / ".paid-attempts"
    directory.mkdir(parents=True, exist_ok=True)
    receipt = {field: attempt.get(field) for field in ("provider", "started_at", "prompt_bytes", "cost_usd")}
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False, encoding="utf-8") as stream:
            temp = Path(stream.name)
            json.dump(receipt, stream)
        os.replace(temp, directory / f"{key}.json")
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@lru_cache(maxsize=1024)
def _paid_attempts(path, modified_ns, size):
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else [data]
    attempts = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        requests = [row] if row.get("provider") == "openrouter_paid" else row.get("requests", [])
        for attempt in requests:
            if isinstance(attempt, dict) and attempt.get("provider") == "openrouter_paid":
                attempts.append((_paid_attempt_key(attempt), attempt.get("cost_usd")))
    return attempts


def recorded_paid_spend(paths):
    """Deduplicate receipts copied into both run metrics and benchmark reports."""
    amounts = {}
    for path in set(paths):
        try:
            stat = path.stat()
            attempts = _paid_attempts(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError):
            continue
        for key, cost in attempts:
            if cost is not None or key not in amounts:
                amounts[key] = cost
    known = [price for price in amounts.values() if price is not None]
    usd = math.fsum(known)
    return {"usd": usd, "pkr": usd * USD_TO_PKR, "recorded_attempts": len(amounts),
            "attempts_without_charge": len(amounts) - len(known)}


@contextmanager
def measure(stats, name):
    """Record wall time even on failure, excluding time in separately measured child stages."""
    parent = stats.get("_stage")
    current = {"name": name, "child_seconds": 0.0}
    stats["_stage"] = current
    started = time.perf_counter()
    try:
        yield
    except Exception:
        stats.setdefault("failed_stage", name)
        raise
    finally:
        elapsed = time.perf_counter() - started
        stages = stats.setdefault("stage_seconds", {})
        stages[name] = stages.get(name, 0.0) + elapsed - current["child_seconds"]
        if parent is None:
            stats.pop("_stage")
        else:
            parent["child_seconds"] += elapsed
            stats["_stage"] = parent


def with_latency_breakdown(row):
    """Use only usable responses for model latency, including on older saved runs."""
    requests = row.get("requests", [])
    failed = [request for request in requests if request.get("status") != "success"
              or (request.get("finish_reason") or "").lower() in {"length", "max_tokens"}]
    successful = len(requests) - len(failed)
    failed_seconds = sum(request.get("seconds", 0) for request in failed)
    request_seconds = sum(request.get("seconds", 0) for request in requests)
    model_seconds = request_seconds - failed_seconds
    stages = {}
    for name, detail in row.get("stages", {}).items():
        failed_here = sum(request.get("seconds", 0) for request in failed if request.get("stage") == name)
        stages[name] = {
            **detail,
            "successful_request_seconds": round(max(0, detail["provider_seconds"] - failed_here), 4),
            "failed_request_seconds": round(failed_here, 4),
        }
    slowest = max(stages, key=lambda name: stages[name]["seconds"], default=None)
    bottleneck = None
    if slowest:
        detail = stages[slowest]
        component = max(
            ("successful_request_seconds", "failed_request_seconds", "retry_wait_seconds", "local_seconds"),
            key=detail.get,
        )
        bottleneck = {"stage": slowest, "component": component, **detail}
    elapsed = row.get("total_seconds")
    latency = None
    accepted_truncation = any(request.get("status") == "success" for request in failed)
    retry_seconds = row.get("retry_wait_seconds", 0)
    parallel_work = row.get("parallel_retry_work_seconds")
    parallel_wall = row.get("parallel_retry_wall_seconds")
    parallel_unmeasured = (row.get("chapter_workers", 1) > 1 and bool(failed or retry_seconds)
                           and (parallel_work is None or parallel_wall is None))
    if (elapsed is not None and row.get("status") not in {"failed", "fallback", "provider_unavailable", "stopped"}
            and not accepted_truncation and not parallel_unmeasured):
        excluded = max(0, retry_seconds + failed_seconds - (parallel_work or 0)) + (parallel_wall or 0)
        latency = round(max(0, elapsed - excluded), 4)
    return {
        **row,
        **paid_openrouter_cost(requests),
        "stages": stages,
        "bottleneck": bottleneck,
        "latency_seconds": latency,
        "successful_request_seconds": round(model_seconds, 4),
        "failed_request_seconds": round(failed_seconds, 4),
        "avg_seconds_per_request": round(model_seconds / successful, 4) if successful else None,
    }


def summarize(stats, seconds):
    requests = stats.get("requests", [])
    inputs = sum(r.get("input_tokens") or 0 for r in requests)
    outputs = sum(r.get("output_tokens") or 0 for r in requests)
    total = sum(r.get("total_tokens") or 0 for r in requests)
    retry_waits = stats.get("retry_waits", [])
    stages = {}
    for name, elapsed in stats.get("stage_seconds", {}).items():
        remote = sum(r["seconds"] for r in requests if r.get("stage") == name)
        waiting = sum(r["seconds"] for r in retry_waits if r.get("stage") == name)
        stages[name] = {
            "seconds": round(elapsed, 4),
            "provider_seconds": round(remote, 4),
            "retry_wait_seconds": round(waiting, 4),
            "local_seconds": round(max(0.0, elapsed - remote - waiting), 4),
        }
    known_costs = [r["cost_usd"] for r in requests if r.get("cost_usd") is not None]
    peak_rpm, peak_input_tpm, peak_total_tpm = 0, 0, 0
    from datetime import datetime
    for request in requests:
        end = datetime.fromisoformat(request["started_at"]).timestamp()
        window = [r for r in requests
                  if 0 <= end - datetime.fromisoformat(r["started_at"]).timestamp() < 60]
        peak_rpm = max(peak_rpm, len(window))
        peak_input_tpm = max(peak_input_tpm, sum(r.get("input_tokens") or 0 for r in window))
        peak_total_tpm = max(peak_total_tpm, sum(r.get("total_tokens") or 0 for r in window))
    return with_latency_breakdown({
        "request_count": len(requests),
        "failed_requests": sum(r["status"] != "success" for r in requests),
        "cache_hits": stats.get("cache_hits", 0),
        "input_tokens": inputs, "output_tokens": outputs, "total_tokens": total,
        "reasoning_tokens": sum(r.get("reasoning_tokens") or 0 for r in requests),
        "prompt_bytes": sum(r.get("prompt_bytes", 0) for r in requests),
        "rate_limited_requests": sum(r.get("http_status") == 429 for r in requests),
        "retry_wait_seconds": round(sum(r["seconds"] for r in retry_waits), 4),
        "rate_limit_wait_seconds": round(sum(r["seconds"] for r in retry_waits
                                            if r["reason"] == "rate_limit"), 4),
        "provider_wait_seconds": round(sum(r["seconds"] for r in retry_waits
                                          if r["reason"] in {"rate_limit", "provider_http", "provider_transport"}), 4),
        "parallel_retry_work_seconds": stats.get("parallel_retry_work_seconds"),
        "parallel_retry_wall_seconds": stats.get("parallel_retry_wall_seconds"),
        "stages": stages,
        "failed_stage": stats.get("failed_stage"),
        "planner": stats.get("planner"),
        "planner_fallback": stats.get("planner_fallback"),
        "embedding_model": stats.get("embedding_model"),
        "group_count": stats.get("group_count"),
        "chapter_count": stats.get("chapter_count"),
        "chapter_workers": stats.get("chapter_workers", 1),
        "chapter_fallback_count": stats.get("chapter_fallback_count"),
        "chapter_fallback_reason": stats.get("chapter_fallback_reason"),
        "chapter_synthesis_fallback": stats.get("chapter_synthesis_fallback"),
        "coverage_cleanup": stats.get("coverage_cleanup"),
        "usage_unknown_requests": sum(r.get("total_tokens") is None for r in requests),
        "total_seconds": round(seconds, 4),
        "request_seconds": round(sum(r["seconds"] for r in requests), 4),
        "avg_rpm": round(len(requests) * 60 / seconds, 2) if seconds else None,
        "avg_input_tpm": round(inputs * 60 / seconds, 2) if seconds else None,
        "peak_60s_rpm": peak_rpm, "peak_60s_input_tpm": peak_input_tpm,
        "peak_60s_total_tpm": peak_total_tpm,
        "known_cost_usd": sum(known_costs),
        "cost_usd": sum(known_costs) if len(known_costs) == len(requests) else None,
        "requests": requests,
    })


def save_metrics(directory, run_id, metrics):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{run_id}.metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8")


def export_report(directory):
    """Build spreadsheet-friendly tables and a readable report from saved runs."""
    import csv
    directory = Path(directory)
    runs, requests = [], []
    for path in sorted(directory.glob("*.metrics.json")):
        data = with_latency_breakdown(json.loads(path.read_text(encoding="utf-8")))
        run_id = path.name.removesuffix(".metrics.json")
        runs.append({"run_id": run_id, **{k: v for k, v in data.items()
                                        if k != "requests"}})
        for number, request in enumerate(data.get("requests", []), 1):
            requests.append({"run_id": run_id, "attempt": number, **request})
    target = directory / "reports"
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in (("runs", runs), ("requests", requests)):
        fields = list(dict.fromkeys(key for row in rows for key in row))
        with (target / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows({key: json.dumps(value) if isinstance(value, (dict, list)) else value
                              for key, value in row.items()} for row in rows)
    lines = ["# Pipeline metrics", "",
             "Refresh with `.venv/bin/python -m app.metrics` from the project directory.",
             "", "Blank CSV cells and ? below mean unknown. Token sums include known usage only; zero with unknown requests does not establish zero usage. Rates cover each run only.",
             "", "| Run | File | Status | Requests | Failed | Input tokens | Output tokens | Unknown-usage requests | Elapsed seconds | Latency seconds | Avg successful request seconds | Cost USD |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in runs:
        def cell(key):
            value = row.get(key)
            return str(value).replace("|", "/").replace("\n", " ") if value is not None else "?"
        lines.append("| " + " | ".join(cell(key) for key in (
            "run_id", "source_name", "status", "request_count", "failed_requests",
            "input_tokens", "output_tokens", "usage_unknown_requests", "total_seconds", "latency_seconds",
            "avg_seconds_per_request", "cost_usd")) + " |")
    for row in runs:
        if row.get("error"):
            lines.extend(["", f"Run {row['run_id']} failed", "", str(row["error"])])
    (target / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    print(export_report(Path(__file__).resolve().parent.parent / "data" / "outputs"))
