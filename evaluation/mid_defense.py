"""Prepare the two planned defense lessons and summarize entered pilot results."""

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from pypdf import PdfReader, PdfWriter

from app.metrics import with_latency_breakdown
from app.pipeline.extract import extract
from app.pipeline.run_deck import make_slides
from app.pptx_export import export_powerpoint
from evaluation.pricing import deepseek_flash_estimate


ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "data" / "outputs"
SAMPLE = ROOT / "samples" / "Week_08_Floyd_Warshall_and_Johnson_APSP.pptx"
TOPICS = {
    "floyd": ("ec1754af8696", "F1", "F2"),
    "johnson": ("a74d476a73db", "J2", "J1"),
}
ASSIGNMENTS = (("F1", "J1"), ("F2", "J2"), ("J1", "F1"), ("J2", "F2"))
PILOT_FIELDS = ("participant", "artifact", "interest_1_to_5", "q1", "q2", "application")
REVIEW_FIELDS = ("reviewer", "topic", "artifact", "concepts_present", "concepts_total", "major_errors",
                 "answerability_0_to_2", "order_0_to_2", "curiosity_0_to_2", "evidence")
WORKFLOW_FIELDS = ("topic", "artifact", "product", "model", "usable", "elapsed_seconds", "edits", "notes")
EVIDENCE_FIELDS = ("topic", "method", "run_id", "model", "placed_units", "source_units", "input_tokens",
                   "output_tokens", "latency_seconds", "total_seconds", "deepseek_flash_expected_pkr")


def _csv(path, fields, rows):
    if path.exists():
        return
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        writer.writerows(rows)


def _pdf(path, target, profile):
    converter = shutil.which("libreoffice") or shutil.which("soffice")
    if not converter:
        raise SystemExit("LibreOffice is required to render the matched pilot PDFs.")
    subprocess.run(
        [converter, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--convert-to",
         "pdf", "--outdir", str(target), str(path)],
        check=True, capture_output=True, text=True, timeout=90,
    )
    pdf = target / f"{path.stem}.pdf"
    if not pdf.is_file():
        raise RuntimeError(f"LibreOffice did not render {path.name}")
    return pdf


def prepare(target):
    target.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    lesson_edits = json.loads(Path(__file__).with_name("mid_defense_lessons.json").read_text(encoding="utf-8"))
    manifest = {}
    evidence = []
    with TemporaryDirectory() as temporary:
        work = Path(temporary)
        profile = work / "profile"
        original = PdfReader(_pdf(SAMPLE, work, profile))
        for topic, (batch, original_code, deckly_code) in TOPICS.items():
            reports = json.loads((OUTPUTS / "benchmarks" / batch / "results.json").read_text())
            for report in reports:
                if report["phase"] == "methods" and report["status"] == "success":
                    fields = {**with_latency_breakdown(report), **report["quality"], **deepseek_flash_estimate(report),
                              "topic": topic, "method": report["approach"],
                              "model": report["benchmark_model"] if report["request_count"] else "Local"}
                    evidence.append([fields[key] for key in EVIDENCE_FIELDS])
            row = next(row for row in reports if row["phase"] == "methods"
                       and row["approach"] == "embedding" and row["status"] == "success")
            if row["source_sha256"] != fingerprint:
                raise ValueError(f"{topic} benchmark used a different source file.")
            first, last = row["slides"]
            units, _, visuals, _ = extract(SAMPLE, with_visuals=True, slide_range=(first, last))
            result = json.loads((OUTPUTS / f"{row['run_id']}.json").read_text())
            if {unit["id"] for unit in units} != set(result["ids"]):
                raise ValueError(f"{topic} source IDs differ from those saved by the benchmark.")
            result.update(slides=make_slides(result["pyramid"], units, visuals), visuals=visuals)
            deck = target / f"{deckly_code}.pptx"
            deck.write_bytes(export_powerpoint(result))
            _pdf(deck, target, profile)
            slides = PdfWriter()
            for page in range(first - 1, last):
                slides.add_page(original.pages[page])
            slides.write(target / f"{original_code}.pdf")
            demo = []
            for card in lesson_edits[topic]:
                ids = card.get("source_ids")
                if ids and not set(ids) <= set(result["ids"]):
                    raise ValueError(f"{topic} demonstration cites an unknown source ID.")
                if ids:
                    demo.append({"title": card["title"], "content": [{"text": card["text"], "source_ids": ids}]})
                else:
                    demo.append({"kind": "opening", "title": card["title"], "setup": card["setup"]})
            demo_deck = target / f"{topic}-demo.pptx"
            demo_deck.write_bytes(export_powerpoint({"slides": demo, "pyramid": result["pyramid"]}))
            _pdf(demo_deck, target, profile)
            manifest[topic] = {
                "original": original_code, "deckly": deckly_code, "slides": [first, last],
                "run_id": row["run_id"], "model": row["benchmark_model"], "method": row["approach"],
                "placed": row["quality"]["placed_units"], "source_units": row["quality"]["source_units"],
                "demo": demo_deck.name, "demo_edited": True,
            }
    (target / "coordinator-key.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assignments = [(f"P{i + 1:02}", *ASSIGNMENTS[i % len(ASSIGNMENTS)]) for i in range(12)]
    _csv(target / "assignments.csv", ("participant", "first", "second"), assignments)
    _csv(target / "pilot-responses.csv", PILOT_FIELDS, [])
    _csv(target / "artifact-ratings.csv", REVIEW_FIELDS, [])
    _csv(target / "workflow.csv", WORKFLOW_FIELDS, [])
    with (target / "technical-evidence.csv").open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows([EVIDENCE_FIELDS, *evidence])
    print(f"Prepared PowerPoint decks, matched PDFs, and recording sheets in {target}.")


def _rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def report(target):
    manifest = json.loads((target / "coordinator-key.json").read_text())
    formats = {item[condition]: condition for item in manifest.values() for condition in ("deckly", "original")}
    assigned = {row["participant"]: {row["first"], row["second"]} for row in _rows(target / "assignments.csv")}
    participants = defaultdict(dict)
    for row in _rows(target / "pilot-responses.csv"):
        condition = formats[row["artifact"]]
        participant = row["participant"].strip()
        interest = int(row["interest_1_to_5"])
        quiz = [int(row[field]) for field in ("q1", "q2", "application")]
        if (row["artifact"] not in assigned.get(participant, set()) or condition in participants[participant]
                or not 1 <= interest <= 5 or not set(quiz) <= {0, 1}):
            raise ValueError(f"Invalid or duplicate pilot response for {participant!r}.")
        participants[participant][condition] = (interest, sum(quiz), quiz[-1])
    pairs = [pair for pair in participants.values() if len(pair) == 2]
    print(f"Student pilot: {len(pairs)} complete pairs, {len(participants) - len(pairs)} incomplete.")
    if pairs:
        interest_diff = [pair["deckly"][0] - pair["original"][0] for pair in pairs]
        print("Interest rated higher / same / lower for Deckly:",
              sum(d > 0 for d in interest_diff), sum(d == 0 for d in interest_diff), sum(d < 0 for d in interest_diff))
        for condition in ("deckly", "original"):
            print(f"{condition}: median quiz score {median(pair[condition][1] for pair in pairs):g}/3, "
                  f"application correct {sum(pair[condition][2] for pair in pairs)}/{len(pairs)}.")
    ratings = defaultdict(list)
    for row in _rows(target / "artifact-ratings.csv"):
        ratings[row["topic"], row["artifact"]].append(row)
    print(f"Artifact quality: {sum(map(len, ratings.values()))} submitted ratings.")
    for (topic, artifact), rows in sorted(ratings.items()):
        scores = ", ".join(f"{key} median {median(int(row[key + '_0_to_2']) for row in rows):g}/2"
                           for key in ("answerability", "order", "curiosity"))
        print(f"{topic} / {artifact}: {len(rows)} ratings, "
              f"{sum(int(row['major_errors']) > 0 for row in rows)} with major errors, "
              f"concepts {', '.join(row['concepts_present'] + '/' + row['concepts_total'] for row in rows)}, {scores}.")
    workflow = _rows(target / "workflow.csv")
    print(f"Workflow: {len(workflow)} timed runs.")
    for row in workflow:
        print(f"{row['topic']} / {row['product']} ({row['model']}): usable {row['usable']}, "
              f"{row['elapsed_seconds']} seconds, {row['edits']} edits.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "report"))
    parser.add_argument("--output", type=Path, default=OUTPUTS / "mid-defense")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.output.resolve())
    else:
        report(args.output)


if __name__ == "__main__":
    main()
