"""Compare Deckly methods on identical slides using one verified model."""
import argparse
import csv
import getpass
import hashlib
import json
import math
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from app import llm
from app.metrics import measure, save_metrics, summarize, with_latency_breakdown
from app.pipeline.check_details import find_missed
from app.pipeline.extract import extract
from app.pipeline.run_deck import APPROACHES, run_extracted
from app.pipeline.slide_plan import write_plan
from evaluation.pricing import deepseek_flash_estimate
from evaluation.score_structure import score


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def save_run(output, result, record):
    record = with_latency_breakdown(record)
    run_id = uuid.uuid4().hex
    output.mkdir(parents=True, exist_ok=True)
    if result is not None:
        result.update(run_id=run_id, source_name=record["source_name"], transformed_at=record["started_at"])
        (output / f"{run_id}.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        metadata = {"id": run_id, "filename": record["source_name"], "transformed_at": record["started_at"]}
        (output / f"{run_id}.meta.json").write_text(json.dumps(metadata), encoding="utf-8")
    save_metrics(output, run_id, record)
    return {"run_id": run_id, **record}


def run_method(args, source, approach, timings, metadata, on_provider_wait, cancel_event=None):
    stats = {"stage_seconds": dict(timings), "on_provider_wait": on_provider_wait, "cancel_event": cancel_event}
    record = {**metadata, "approach": approach, "phase": "methods", "started_at": utc_now()}
    start = time.perf_counter() - timings["extraction"]
    result = None
    try:
        result = run_extracted(source, approach, stats, planner="local", started=start)
        fallback = stats.get("chapter_fallback_reason") or stats.get("chapter_synthesis_fallback")
        record.update(status="fallback" if fallback else "success", quality=score(result, source),
                      question_style=result["meta"]["question_style"])
        if fallback:
            record["error"] = fallback
    except (llm.ProviderUnavailable, llm.ModelMismatch) as exc:
        record.update(status="provider_unavailable", error=str(exc))
    except llm.RunCancelled as exc:
        record.update(status="stopped", error=str(exc))
    except llm.LLMError as exc:
        record.update(status="failed", error=str(exc))
    metrics = result["meta"]["metrics"] if result is not None else summarize(stats, time.perf_counter() - start)
    return result, save_run(args.output, result, {**record, **metrics})


def compare_planner(args, source, result, tree_run, planner, metadata, on_provider_wait, cancel_event=None):
    record = {**metadata, "approach": tree_run["approach"], "phase": "planner_ab",
              "tree_run_id": tree_run["run_id"], "requested_planner": planner, "started_at": utc_now()}
    stats = {"on_provider_wait": on_provider_wait, "cancel_event": cancel_event}
    start = time.perf_counter()
    variant = None
    try:
        with measure(stats, "slide_plan"):
            plan = write_plan(result["pyramid"], source[0], stats, planner)
        variant = {**result, "plan_text": plan, "details_missed": find_missed(source[0], source[1], plan)}
        record.update(status="fallback" if stats.get("planner_fallback") else "success",
                      quality=score(variant, source))
    except (llm.ProviderUnavailable, llm.ModelMismatch) as exc:
        record.update(status="provider_unavailable", error=str(exc))
    except llm.RunCancelled as exc:
        record.update(status="stopped", error=str(exc))
    except llm.LLMError as exc:
        record.update(status="failed", error=str(exc))
    metrics = summarize(stats, sum(stats.get("stage_seconds", {}).values()))
    row = save_run(args.output, None, {**record, **metrics})
    if variant is not None:
        report_dir = args.output / "benchmarks" / metadata["benchmark_id"]
        report_dir.mkdir(parents=True, exist_ok=True)
        suffix = f"-{metadata['max_output_tokens']}" if planner == "llm" and metadata.get("max_output_tokens") else ""
        (report_dir / f"planner-{planner}{suffix}.txt").write_text(variant["plan_text"], encoding="utf-8")
    return row


def write_results_csv(stream, rows):
    csv_rows = []
    for saved in rows:
        row = with_latency_breakdown(saved)
        flat = {key: value for key, value in row.items() if not isinstance(value, (dict, list))}
        flat.update(deepseek_flash_estimate(row))
        flat.update(row.get("quality", {}))
        flat.update({f"{stage}_seconds": info["seconds"] for stage, info in row["stages"].items()})
        flat["bottleneck"] = (row["bottleneck"] or {}).get("stage")
        flat["bottleneck_component"] = (row["bottleneck"] or {}).get("component")
        flat["actual_models"] = ", ".join(sorted({r["served_model"] for r in row["requests"] if r.get("served_model")}))
        csv_rows.append(flat)
    writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(key for row in csv_rows for key in row)))
    writer.writeheader()
    writer.writerows(csv_rows)


def export(output, benchmark_id, rows):
    target = output / "benchmarks" / benchmark_id
    target.mkdir(parents=True, exist_ok=True)
    checkpoint = target / f".results-{uuid.uuid4().hex}.json"
    checkpoint.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    checkpoint.replace(target / "results.json")
    with (target / "results.csv").open("w", newline="", encoding="utf-8") as stream:
        write_results_csv(stream, rows)
    summary = []
    for method in dict.fromkeys(row["approach"] for row in rows if row["phase"] == "methods"):
        attempts = [row for row in rows if row["phase"] == "methods" and row["approach"] == method]
        completed = [row for row in attempts if row["status"] == "success"]
        full_usage = [row for row in completed if not row["usage_unknown_requests"]]
        latencies = [row["latency_seconds"] for row in completed if row["latency_seconds"] is not None]
        summary.append({
            "method": method,
            "total_runs": len(attempts),
            "completed_runs": len(completed),
            "provider_unavailable_runs": sum(row["status"] == "provider_unavailable" for row in attempts),
            "full_usage_runs": len(full_usage),
            "median_seconds": round(median(row["total_seconds"] for row in completed), 4) if completed else None,
            "median_latency_seconds": round(median(latencies), 4) if latencies else None,
            "median_rate_limit_wait_seconds": round(median(row["rate_limit_wait_seconds"] for row in completed), 4) if completed else None,
            "median_provider_wait_seconds": round(median(row["provider_wait_seconds"] for row in completed), 4) if completed else None,
            "median_prompt_bytes": median(row["prompt_bytes"] for row in completed) if completed else None,
            "median_input_tokens": median(row["input_tokens"] for row in full_usage) if full_usage else None,
            "median_output_tokens": median(row["output_tokens"] for row in full_usage) if full_usage else None,
            "rate_limited_attempts": sum(row["rate_limited_requests"] for row in attempts),
            "failed_attempts": sum(row["failed_requests"] for row in attempts),
        })
    if summary:
        with (target / "summary.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(summary[0]))
            writer.writeheader()
            writer.writerows(summary)
    return target


def run(args, *, benchmark_id=None, source_name=None, on_source=None, on_run=None, on_provider_wait=None,
        should_stop=None, cancel_event=None):
    stats = {}
    with measure(stats, "extraction"):
        source = extract(args.deck, with_visuals=True, slide_range=args.slides)
    benchmark_id = benchmark_id or uuid.uuid4().hex[:12]
    metadata = {
        "benchmark_id": benchmark_id,
        "source_name": source_name or args.deck.name,
        "source_sha256": hashlib.sha256(args.deck.read_bytes()).hexdigest(),
        "slides": args.slides,
        "benchmark_provider": args.provider,
        "benchmark_model": args.model,
        "benchmark_endpoint": args.endpoint,
        "benchmark_cache": "Deckly response cache bypassed",
        "max_output_tokens": args.max_output_tokens,
        "max_retry_wait_seconds": args.retry_wait_limit,
        "prompt_byte_budget": int(llm.os.getenv("LLM_PROMPT_BYTE_BUDGET", "0")),
        "extraction_shared": True,
    }
    rows = []
    tree = None
    if on_source:
        on_source(source)
    if should_stop and should_stop():
        raise BenchmarkStopped()
    config = llm.PinnedModel(args.provider, args.model, args.endpoint, args.timeout,
                             args.max_output_tokens, args.retry_wait_limit, getattr(args, "paid_approved", False),
                             billing_directory=args.output)
    with llm.use_pinned_model(config):
        for repeat in range(args.repeats):
            offset = repeat % len(args.methods)
            for method in args.methods[offset:] + args.methods[:offset]:
                if should_stop and should_stop():
                    raise BenchmarkStopped()
                result, row = run_method(args, source, method, stats["stage_seconds"],
                                         {**metadata, "repeat": repeat + 1}, on_provider_wait, cancel_event)
                rows.append(row)
                export(args.output, benchmark_id, rows)
                if on_run:
                    on_run(row)
                print(f"{method} #{repeat + 1}: {row['status']} · {row['total_seconds']:.3f} s elapsed · "
                      f"{row['request_count']} attempts", flush=True)
                if tree is None and result is not None and method != "local":
                    tree = result, row
        if args.planner_ab and tree:
            for planner in ("local", "llm"):
                if should_stop and should_stop():
                    raise BenchmarkStopped()
                row = compare_planner(args, source, *tree, planner, metadata, on_provider_wait, cancel_event)
                rows.append(row)
                export(args.output, benchmark_id, rows)
                if on_run:
                    on_run(row)
    return export(args.output, benchmark_id, rows), rows


class BenchmarkStopped(Exception):
    """Cooperative stop requested between benchmark stages."""


def slide_range(value):
    try:
        first, last = (int(number) for number in value.split("-"))
        if 1 <= first <= last:
            return first, last
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Use an inclusive slide range like 6-10.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--slides", type=slide_range, required=True)
    parser.add_argument("--provider", choices=llm.PROVIDERS, required=True)
    parser.add_argument("--model", required=True, help="Explicit served model ID")
    parser.add_argument("--endpoint", help="OpenRouter provider slug (required with OpenRouter)")
    parser.add_argument("--methods", choices=APPROACHES, nargs="+", default=list(APPROACHES))
    parser.add_argument("--timeout", type=float, default=45)
    parser.add_argument("--max-output-tokens", type=int, help="Apply the same output ceiling to every model call")
    parser.add_argument("--retry-wait-limit", type=float, default=llm.rate_limit_wait_budget(),
                        help="Total seconds a method run may spend waiting for temporary provider errors")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--planner-ab", action="store_true")
    parser.add_argument("--output", type=Path, default=llm.ROOT / "data" / "outputs")
    args = parser.parse_args()
    if args.repeats < 1 or args.timeout <= 0 or (args.max_output_tokens is not None and args.max_output_tokens < 1):
        parser.error("Repeats, timeout, and output-token ceiling must be positive.")
    if not math.isfinite(args.retry_wait_limit) or args.retry_wait_limit < 0:
        parser.error("Retry wait limit must be finite and nonnegative.")
    if args.model in {"openrouter/free", "openrouter/auto"}:
        parser.error("Select an explicit model ID for the comparison.")
    if (args.provider in {"openrouter", llm.PAID_OPENROUTER}) != bool(args.endpoint):
        parser.error("Specify an endpoint slug for OpenRouter only.")
    if args.provider == "openrouter" and not args.model.endswith(":free"):
        parser.error("Use openrouter_paid for paid DeepSeek.")
    if set(args.methods) != {"local"} and not llm.providers_status()[args.provider]:
        parser.error(f"No API key configured for {args.provider}.")
    if args.provider == llm.PAID_OPENROUTER and set(args.methods) != {"local"}:
        if not llm.is_paid_deepseek(args.model):
            parser.error("Enter an explicit paid DeepSeek model ID.")
        try:
            llm.require_paid_approval(getpass.getpass("Approve paid DeepSeek: "))
        except llm.PaidApprovalRequired as exc:
            parser.error(str(exc))
        args.paid_approved = True
    try:
        target, rows = run(args)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Benchmark could not run: {exc}\n")
    print(target)
    return int(any(row["status"] != "success" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
