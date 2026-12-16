"""Compare slide composition methods using one saved upstream plan."""

import argparse
import csv
import json
import time
from io import BytesIO, StringIO
from pathlib import Path
from uuid import uuid4

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app import llm
from app.metrics import measure, summarize, with_latency_breakdown
from app.pipeline.run_deck import make_slides
from app.pptx_export import export_powerpoint, render_composition
from app.slide_composition import METHODS, SOURCE_ID, compose
from evaluation.pricing import deepseek_flash_estimate
from evaluation.run_all import utc_now


def fixed_plan(result, snapshot=None):
    """Use stable source IDs for benchmarks saved before slide cards carried them."""
    if not snapshot or not result.get("pyramid") or not snapshot.get("units"):
        return result
    units = snapshot["units"]
    if {unit["id"] for unit in units} != set(result.get("ids", [])):
        return result
    visuals = snapshot.get("visuals", [])
    return {**result, "slides": make_slides(result["pyramid"], units, visuals), "visuals": visuals}


def _linear_quality(payload, result):
    deck = Presentation(BytesIO(payload))
    pictures = [shape for slide in deck.slides for shape in slide.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
    source_ids = set(result.get("ids", []))
    visible_ids = {
        match[0] for slide in deck.slides for shape in slide.shapes
        if shape.has_text_frame and shape.text.startswith("Source ·")
        for match in SOURCE_ID.finditer(shape.text)
    }
    violations = sum(shape.left < 0 or shape.top < 0 or shape.left + shape.width > deck.slide_width
                     or shape.top + shape.height > deck.slide_height for shape in pictures)
    opening = bool(result.get("pyramid")) or any(card.get("kind") == "opening" for card in result.get("slides", []))
    visible = len(visible_ids & source_ids)
    # The baseline paginates raw text and renders pictures on separate slides.
    return {
        "slides": len(deck.slides), "layouts": 1 + bool(pictures) + opening, "source_units": len(source_ids),
        "source_in_notes_or_on_slide": visible, "source_on_slide": visible,
        "images": len(result.get("visuals") or []), "images_embedded": len(pictures),
        "images_with_context": 0, "images_with_same_page_context": 0, "image_bounds_violations": violations,
    }


def composition_csv(rows):
    flat = []
    for row in rows:
        data = {key: value for key, value in row.items() if not isinstance(value, (dict, list))}
        data.update({key: value for key, value in row.get("quality", {}).items() if not isinstance(value, list)})
        data.update(deepseek_flash_estimate(row))
        flat.append(data)
    out = StringIO()
    writer = csv.DictWriter(out, fieldnames=list(dict.fromkeys(key for row in flat for key in row)))
    writer.writeheader()
    writer.writerows(flat)
    return out.getvalue()


def run_composition(result, target, pin=None, *, methods=tuple(METHODS), on_wait=None):
    target.mkdir(parents=True, exist_ok=True)
    rows = []
    config = pin or llm.PinnedModel("", "")
    with llm.use_pinned_model(config):
        for method in methods:
            stats = {"on_rate_limit_wait": on_wait}
            started = time.perf_counter()
            row = {"method": method, "label": METHODS[method], "started_at": utc_now()}
            try:
                if method == "linear":
                    with measure(stats, "render"):
                        payload = export_powerpoint(result)
                    quality = _linear_quality(payload, result)
                    repairs = 0
                else:
                    scenes, repairs = compose(result, method, stats)
                    with measure(stats, "render"):
                        payload, quality = render_composition(result, scenes)
                artifact = f"{method}.pptx"
                temporary = target / f".{uuid4().hex}.pptx"
                temporary.write_bytes(payload)
                temporary.replace(target / artifact)
                row.update(status="success", quality=quality, artifact=artifact, model_sections_repaired=(
                    repairs if method in {"single", "hybrid"} else None))
            except (llm.LLMError, KeyError, ValueError, OSError) as exc:
                row.update(status="failed", error=str(exc))
            elapsed = sum(stats.get("stage_seconds", {}).values())
            metrics = summarize(stats, elapsed or time.perf_counter() - started)
            row.update(metrics, model=(config.model if metrics["request_count"] else None),
                       model_sections=stats.get("composition_candidate_sections", 0))
            rows.append(with_latency_breakdown(row))
    temporary = target / f".{uuid4().hex}.json"
    temporary.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target / "results.json")
    (target / "results.csv").write_text(composition_csv(rows), encoding="utf-8")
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
    pin = llm.PinnedModel(row["benchmark_provider"], row["benchmark_model"], row["benchmark_endpoint"],
                          max_output_tokens=row.get("max_output_tokens"), retry_wait_limit=args.retry_wait_limit)
    target = batch / "composition" / args.run_id
    comparison = run_composition(fixed_plan(result, snapshot), target, pin, methods=args.methods)
    for item in comparison:
        print(f"{item['label']}: {item['status']} ({item['total_seconds']:.2f} s)")
        if item.get("error"):
            print(item["error"])
    print(target)
    return int(any(item["status"] != "success" for item in comparison))


if __name__ == "__main__":
    raise SystemExit(main())
