"""Compare slide composition methods using one saved upstream plan."""

import argparse
import csv
import getpass
import json
import time
from io import StringIO
from pathlib import Path
from uuid import uuid4

from app import llm
from app.metrics import measure, summarize, with_latency_breakdown
from app.pipeline.run_deck import make_slides
from app.pipeline.slide_visuals import restore_visuals
from app.pptx_export import render_composition
from app.slide_composition import METHODS, compose, lesson_cards
from evaluation.pricing import deepseek_flash_estimate
from evaluation.run_all import utc_now


COMPOSITION_REVISION = 9


def fixed_plan(result, snapshot=None):
    """Use stable source IDs for benchmarks saved before slide cards carried them."""
    if not snapshot or not result.get("pyramid") or not snapshot.get("units"):
        return result
    units = snapshot["units"]
    if {unit["id"] for unit in units} != set(result.get("ids", [])):
        return result
    visuals = snapshot.get("visuals", [])
    return {**result, "slides": make_slides(result["pyramid"], units, visuals), "visuals": visuals}


def composition_csv(rows):
    flat = []
    for row in rows:
        data = {key: value for key, value in row.items() if not isinstance(value, (dict, list))}
        data.update({key: value for key, value in row.get("quality", {}).items() if not isinstance(value, list)})
        data.update(deepseek_flash_estimate(row))
        if review := row.get("review_notes"):
            data["review_notes"] = json.dumps(review, ensure_ascii=False)
        flat.append(data)
    out = StringIO()
    writer = csv.DictWriter(out, fieldnames=list(dict.fromkeys(key for row in flat for key in row)))
    writer.writeheader()
    writer.writerows(flat)
    return out.getvalue()


def run_composition(result, target, pin=None, *, methods=tuple(METHODS), on_wait=None,
                    on_row=None, on_attempt=None, on_method=None, cancel_event=None):
    target.mkdir(parents=True, exist_ok=True)
    report = target / "results.json"
    rows = json.loads(report.read_text(encoding="utf-8")) if report.exists() else []
    rows = [row for row in rows if row.get("method") not in methods]
    config = pin or llm.PinnedModel("", "")
    with llm.use_pinned_model(config):
        for method in methods:
            if cancel_event and cancel_event.is_set():
                break
            if on_method:
                on_method(method)
            stats = {"on_provider_wait": on_wait, "on_provider_attempt": on_attempt,
                     "cancel_event": cancel_event}
            started = time.perf_counter()
            row = {"method": method, "label": METHODS[method], "started_at": utc_now(),
                   "composition_revision": COMPOSITION_REVISION}
            try:
                scenes, _ = compose(result, method, stats)
                with measure(stats, "render"):
                    payload, quality = render_composition(result, scenes)
                artifact = f"{method}.pptx"
                temporary = target / f".{uuid4().hex}.pptx"
                temporary.write_bytes(payload)
                temporary.replace(target / artifact)
                # The browser views show these exact cards, so Compare matches the PowerPoint and Home.
                cards = f"{method}.cards.json"
                temporary = target / f".{uuid4().hex}.json"
                temporary.write_text(json.dumps(lesson_cards(scenes, include_notes=True), ensure_ascii=False),
                                     encoding="utf-8")
                temporary.replace(target / cards)
                row.update(status="success", quality=quality, artifact=artifact, cards=cards,
                           authored_slides=stats.get("authored_slides", 0),
                           authored_sections_cited=stats.get("authored_sections_cited", 0))
                if "composition_review_notes" in stats:
                    row["review_notes"] = stats["composition_review_notes"]
                    row["review_note_count"] = len(row["review_notes"])
            except llm.RunCancelled as exc:
                row.update(status="stopped", error=str(exc))
            except (llm.ProviderUnavailable, llm.ModelMismatch) as exc:
                row.update(status="provider_unavailable", error=str(exc))
            except (llm.LLMError, KeyError, ValueError, OSError) as exc:
                row.update(status="failed", error=str(exc))
            elapsed = sum(stats.get("stage_seconds", {}).values())
            metrics = summarize(stats, elapsed or time.perf_counter() - started)
            row.update(metrics, model=(config.model if metrics["request_count"] else None),
                       model_sections=stats.get("composition_candidate_sections", 0),
                       max_output_tokens=config.max_output_tokens,
                       cached_input_tokens=sum(item.get("cached_input_tokens") or 0
                                               for item in metrics["requests"]))
            rows.append(with_latency_breakdown(row))
            temporary = target / f".{uuid4().hex}.json"
            temporary.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(report)
            (target / "results.csv").write_text(composition_csv(rows), encoding="utf-8")
            if on_row:
                on_row(rows, None)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path, help="Directory containing the saved benchmark results")
    parser.add_argument("run_id", help="Successful method run whose question plan will be held fixed")
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=list(METHODS))
    parser.add_argument("--retry-wait-limit", type=float, default=90)
    args = parser.parse_args()
    batch = args.batch.resolve()
    rows = json.loads((batch / "results.json").read_text(encoding="utf-8"))
    row = next((row for row in rows if row["run_id"] == args.run_id
                and row["phase"] == "methods" and row["status"] == "success"), None)
    if row is None:
        parser.error("Choose a successful method run in the specified batch.")
    source_path = batch / "source.json"
    snapshot = json.loads(source_path.read_text(encoding="utf-8")) if source_path.exists() else None
    result = json.loads((batch.parent.parent / f"{args.run_id}.json").read_text(encoding="utf-8"))
    paid = row["benchmark_provider"] == llm.PAID_OPENROUTER and bool(set(args.methods) - {"rules", "linear"})
    if paid:
        try:
            llm.require_paid_approval(getpass.getpass("Approve paid DeepSeek: "))
        except llm.PaidApprovalRequired as exc:
            parser.error(str(exc))
    pin = llm.PinnedModel(row["benchmark_provider"], row["benchmark_model"], row["benchmark_endpoint"],
                          paid_approved=paid, billing_directory=batch.parent.parent,
                          max_output_tokens=row.get("max_output_tokens"), retry_wait_limit=args.retry_wait_limit)
    target = batch / "composition" / args.run_id
    result = fixed_plan(result, snapshot)
    original = batch / f'original{Path(row["source_name"]).suffix.casefold()}'
    result["visuals"] = restore_visuals(result.get("visuals") or [], original, row["slides"])
    comparison = run_composition(result, target, pin, methods=args.methods)
    for item in comparison:
        print(f"{item['label']}: {item['status']} ({item['total_seconds']:.2f} s)")
        if item.get("error"):
            print(item["error"])
    print(target)
    return int(any(item["status"] != "success" for item in comparison))


if __name__ == "__main__":
    raise SystemExit(main())
