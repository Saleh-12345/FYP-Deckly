"""Run metrics use provider usage counts and include every network attempt."""
import json
from pathlib import Path


def summarize(stats, seconds):
    requests = stats.get("requests", [])
    inputs = sum(r.get("input_tokens") or 0 for r in requests)
    outputs = sum(r.get("output_tokens") or 0 for r in requests)
    total = sum(r.get("total_tokens") or 0 for r in requests)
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
    return {
        "request_count": len(requests),
        "failed_requests": sum(r["status"] != "success" for r in requests),
        "cache_hits": stats.get("cache_hits", 0),
        "input_tokens": inputs, "output_tokens": outputs, "total_tokens": total,
        "usage_unknown_requests": sum(r.get("total_tokens") is None for r in requests),
        "total_seconds": round(seconds, 4),
        "request_seconds": round(sum(r["seconds"] for r in requests), 4),
        "avg_seconds_per_request": round(sum(r["seconds"] for r in requests) / len(requests), 4) if requests else None,
        "avg_rpm": round(len(requests) * 60 / seconds, 2) if seconds else None,
        "avg_input_tpm": round(inputs * 60 / seconds, 2) if seconds else None,
        "peak_60s_rpm": peak_rpm, "peak_60s_input_tpm": peak_input_tpm,
        "peak_60s_total_tpm": peak_total_tpm,
        "known_cost_usd": sum(known_costs),
        "cost_usd": sum(known_costs) if len(known_costs) == len(requests) else None,
        "requests": requests,
    }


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
        data = json.loads(path.read_text(encoding="utf-8"))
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
             "", "| Run | File | Status | Requests | Failed | Input tokens | Output tokens | Unknown-usage requests | Seconds | Avg request seconds | Cost USD |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in runs:
        def cell(key):
            value = row.get(key)
            return str(value).replace("|", "/").replace("\n", " ") if value is not None else "?"
        lines.append("| " + " | ".join(cell(key) for key in (
            "run_id", "source_name", "status", "request_count", "failed_requests",
            "input_tokens", "output_tokens", "usage_unknown_requests", "total_seconds",
            "avg_seconds_per_request", "cost_usd")) + " |")
    for row in runs:
        if row.get("error"):
            lines.extend(["", f"Run {row['run_id']} failed", "", str(row["error"])])
    (target / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    print(export_report(Path(__file__).resolve().parent.parent / "data" / "outputs"))
