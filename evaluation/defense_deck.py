"""Build the editable CS mid-defense deck from saved evaluation results."""

import argparse
import json
import re
import shutil
from base64 import b64decode
from io import BytesIO
from pathlib import Path
from statistics import median

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR
from pptx.util import Inches, Pt

from app.metrics import with_latency_breakdown
from app.pptx_export import render_composition
from app.presentation_layout import (LINE, MINT, MUTED, NAVY, ON_DARK, TEAL, TEAL_LIGHT, WHITE,
                                     fitted_text, frame, rect)
from app.slide_composition import Fact


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "outputs"
CREATIVITY = RUNS / "evaluation/3/benchmarks/be0323a405b5"
FINANCE = RUNS / "evaluation/3/benchmarks/7f6ee6e5d314"
FLOYD = RUNS / "benchmarks/ec1754af8696/composition/cc6ab028046547489630cf79bb84d3dc"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def note(slide, speech):
    slide.notes_slide.notes_text_frame.text = speech


def box(slide, heading, text, x, y, w, h=2.5, *, accent=False):
    rect(slide, (x, y, w, h), TEAL_LIGHT if accent else WHITE, LINE, rounded=True)
    fitted_text(slide, heading, (x + .24, y + .25, w - .48, .72), 23, minimum=17, bold=True)
    fitted_text(slide, text, (x + .24, y + 1.05, w - .48, h - 1.25), 18, minimum=14, color=MUTED)


def image(slide, blob, region):
    x, y, width, height = region
    stream = BytesIO(blob)
    with Image.open(stream) as original:
        w, h = original.size
    scale = min(width / w, height / h)
    stream.seek(0)
    slide.shapes.add_picture(stream, Inches(x + (width - w * scale) / 2), Inches(y + (height - h * scale) / 2),
                             Inches(w * scale), Inches(h * scale))


def edge(slide, x1, y1, x2, y2, color):
    connector = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT,
                                           Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    connector.line.color.rgb = RGBColor.from_string(color)
    connector.line.width = Pt(2.3)


def comparison(batch, run_id):
    return {row["method"]: row for row in read(batch / "composition" / run_id / "results.json")}


def build(target):
    hierarchy = [with_latency_breakdown(row) for row in read(RUNS / "benchmarks/13c80c47fa4d/results.json")
                 if row["phase"] == "methods" and row["status"] == "success"]
    creativity = comparison(CREATIVITY, "251e3d1211234feda3576262d7b87360")
    finance = comparison(FINANCE, "1d20ccf00ec240b7bfcb54a8e6ec4617")
    if any(results[method]["status"] != "success" for results in (creativity, finance) for method in ("linear", "rules")):
        raise ValueError("The defense figures require completed linear and rules results for both decks.")

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    deck.core_properties.title = "Deckly · Computer Science FYP Mid-Defense"

    slide = frame(deck, "From lecture files\nto teachable slides", "DECKLY  /  COMPUTER SCIENCE FYP  /  MID-DEFENSE", dark=True)
    fitted_text(slide, "Question-led lessons, editable PowerPoint, and traceable evidence.",
                (.77, 5.03, 10.8, 1.19), 27, minimum=22, color=ON_DARK)
    note(slide, "30 seconds. Start with the gap between a generated outline and a deck someone can teach. "
         "Deckly produces a question pyramid, connects it to the lecture, and composes an editable slide deck.")

    slide = frame(deck, "What changes for the learner?", "WORKED EXAMPLE   /   FLOYD–WARSHALL", "Source · slides 6–7")
    rect(slide, (.76, 2.22, 7.1, 4.36), WHITE, LINE, rounded=True)
    edge(slide, 2.02, 5.08, 6.67, 5.08, "8A9FB5")
    edge(slide, 2.02, 5.08, 4.34, 3.18, TEAL)
    edge(slide, 4.34, 3.18, 6.67, 5.08, TEAL)
    for label, x, y in (("A", 1.74, 4.80), ("B", 4.06, 2.90), ("C", 6.39, 4.80)):
        rect(slide, (x, y, .56, .56), NAVY, rounded=True)
        fitted_text(slide, label, (x + .15, y + .09, .36, .37), 20, color=WHITE, bold=True)
    for label, x, y, color in (("4", 3.00, 3.77, TEAL), ("5", 5.34, 3.77, TEAL), ("12", 4.15, 5.30, MUTED)):
        fitted_text(slide, label, (x, y, .50, .40), 21, color=color, bold=True)
    box(slide, "Make a prediction", "Which route wins when B becomes an allowed intermediate vertex?",
        8.09, 2.22, 4.48, 2.20)
    box(slide, "Reveal the rule", "Via B costs 4 + 5 = 9. Keep 9, the smaller distance.",
        8.09, 4.63, 4.48, 1.95, accent=True)
    note(slide, "45 seconds. Pause for the prediction before revealing 9. These numbers are an authored worked example "
         "of the source recurrence. The automatically generated export is demonstrated separately.")

    slide = frame(deck, "Two stages with a shared source contract", "SYSTEM DESIGN")
    stages = [("01  Extract", "Assign stable IDs to text, formula strings, and pictures."),
              ("02  Build the pyramid", "Choose the opening question and organize the supporting questions."),
              ("03  Compose slides", "Select evidence, choose layouts, and place visuals."),
              ("04  Render and verify", "Write editable PowerPoint and check source and image coverage.")]
    for index, (heading, body) in enumerate(stages):
        box(slide, heading, body, .76 + index * 3.01, 2.38, 2.81, 2.75, accent=index == 2)
    fitted_text(slide, "Source IDs travel through both stages into the deck and speaker notes.",
                (.76, 5.67, 11.82, .76), 23, color=TEAL, bold=True)
    note(slide, "45 seconds. Stage one decides what the student should figure out. Stage two decides what belongs together "
         "on screen. The same upstream plan is reused when measuring alternative composition methods.")

    slide = frame(deck, "Where the model earns its cost", "METHODS   /   QUESTION PYRAMID")
    box(slide, "Single prompt / Stepwise", "Send the full source to one model call, or ask the model to group it before building the hierarchy.",
        .76, 2.36, 3.72, 3.30)
    box(slide, "Title / Embedding / Retrieval", "Group adjacent slides locally. Send compact group evidence to the model for question hierarchy.",
        4.65, 2.36, 3.97, 3.30, accent=True)
    box(slide, "Local-only", "Build the hierarchy and questions in code. This gives the demo a no-provider fallback.",
        8.79, 2.36, 3.78, 3.30)
    note(slide, "35 seconds. Explain that Retrieval selects extra evidence from the uploaded deck, while Embedding uses local "
         "semantic similarity for grouping. The composition stage can run on any of these plans.")

    slide = frame(deck, "Compact prompts cut model token usage", "MEASURED   /   FLOYD–WARSHALL SLIDES 6–10",
                  "Pinned Gemini 3.5 Flash-Lite · 3 completed runs per method · benchmark 13c80c47fa4d")
    counts = {}
    for method in ("single", "stepwise", "hybrid", "embedding", "retrieval"):
        runs = [row for row in hierarchy if row["approach"] == method]
        counts[method] = (int(median(row["input_tokens"] + row["output_tokens"] for row in runs)),
                          median(row["latency_seconds"] for row in runs))
    label = {"single":"Single prompt", "stepwise":"Stepwise", "hybrid":"Title Hybrid",
             "embedding":"Embedding Hybrid", "retrieval":"Retrieval Hybrid"}
    fitted_text(slide, "Median recorded tokens", (3.72, 2.20, 5.0, .36), 14, color=MUTED)
    fitted_text(slide, "Median latency", (10.42, 2.20, 2.10, .36), 14, color=MUTED)
    for index, (method, (tokens, latency)) in enumerate(counts.items()):
        y = 2.83 + index * .66
        fitted_text(slide, label[method], (.76, y, 2.79, .32), 16, bold=method == "embedding")
        rect(slide, (3.72, y, 5.56, .29), WHITE)
        rect(slide, (3.72, y, 5.56 * tokens / max(t for t, _ in counts.values()), .29),
             TEAL if method == "embedding" else "88ADBC")
        fitted_text(slide, f"{tokens:,}", (9.42, y - .015, .95, .36), 15, bold=True)
        fitted_text(slide, f"{latency:.2f} s", (10.66, y - .015, 1.70, .36), 15)
    drop = round(100 * (1 - counts["embedding"][0] / counts["single"][0]))
    fitted_text(slide, f"Embedding used {drop}% fewer recorded tokens than Single prompt.",
                (.76, 6.28, 11.75, .39), 19, color=TEAL, bold=True)
    note(slide, "50 seconds. Same extracted IDs, pinned generative model, and local text planner. Values use recorded tokens. "
         "Some failed provider attempts supplied no usage. Latency removes failed-attempt and retry-wait time. "
         "These measurements describe the selected section.")

    slide = frame(deck, "One question pyramid, four slide composers", "CONTROLLED COMPARISON   /   TWO SAVED PLANS",
                  "Creativity slides 1–10 · Raising Funds slides 1–37 · source plan held fixed per deck")
    headers = ("Method", "Creativity", "Raising Funds", "Finance images with context")
    xs, widths = (.96, 4.35, 6.55, 8.72), (3.20, 1.94, 1.94, 3.58)
    rect(slide, (.76, 2.34, 11.81, .55), NAVY, rounded=True)
    for x, w, heading in zip(xs, widths, headers):
        fitted_text(slide, heading, (x, 2.47, w, .28), 13, color=WHITE, bold=True)
    for index, method in enumerate(("linear", "rules", "single", "hybrid")):
        a, b = creativity[method], finance[method]
        q = b.get("quality")
        a_count = f'{a["quality"]["slides"]} slides' if a["status"] == "success" else "Failed"
        b_count = f'{q["slides"]} slides' if q else ("503 · provider" if "503" in b.get("error", "") else "Failed")
        vals = (b["label"], a_count, b_count,
                f'{q["images_with_same_page_context"]}/{q["images_embedded"]}' if q else "—")
        top = 3.01 + index * .67
        rect(slide, (.76, top, 11.81, .54), TEAL_LIGHT if method == "rules" else WHITE, rounded=True)
        for x, w, value in zip(xs, widths, vals):
            fitted_text(slide, value, (x, top + .12, w, .32), 16, bold=method == "rules")
    q = finance["rules"]["quality"]
    fitted_text(slide, f'Rules retained {q["source_in_notes_or_on_slide"]}/{q["source_units"]} Finance units across slides and notes.',
                (.76, 6.00, 11.82, .53), 20, color=TEAL, bold=True)
    note(slide, "50 seconds. Linear output paginates copied material. Rules and model-based layouts make an evidence-selection "
         "decision and can put the image with same-page text. Keep visible evidence distinct from content retained in notes. "
         "This is engineering evidence, not a student learning result.")

    slide = frame(deck, "Keep the chart and its context together", "VISUAL PLACEMENT   /   RAISING FUNDS",
                  "Original image · Finance S11.2")
    snapshot = read(FINANCE / "source.json")
    graph = next(v for v in snapshot["visuals"] if v["id"] == "S11.2")
    rect(slide, (.76, 2.20, 7.38, 4.35), WHITE, LINE, rounded=True)
    image(slide, b64decode(graph["data_url"].split(",", 1)[1]), (1.04, 2.50, 6.82, 3.73))
    box(slide, "Place by aspect ratio", "Fit diagrams inside a reserved region. Place related text beside portrait images or below wide images.",
        8.42, 2.20, 4.15, 2.13)
    box(slide, "Keep the source link", f'{q["images_embedded"]}/{q["images"]} Finance images embedded. {q["image_bounds_violations"]} image region violations.',
        8.42, 4.53, 4.15, 2.02, accent=True)
    note(slide, "35 seconds. This is an actual source image from the Finance benchmark. "
         "The same-page matching metric measures placement, not whether the text explains the diagram well.")

    slide = frame(deck, "The live demo in three steps", "DEMO", dark=True)
    fitted_text(slide, "1   Upload the lecture\n2   Open the question pyramid\n3   Download and open PowerPoint",
                (.76, 4.91, 11.8, 1.66), 24, minimum=19, color=ON_DARK)
    note(slide, "60–90 seconds. Upload the short APSP section or reopen a saved run. Choose Embedding Hybrid for the pyramid. "
         "Show the question, a source ID, and the PPTX download. Use the saved editable export if the provider asks for a retry.")

    slide = frame(deck, "Which claims can we defend today?", "EVALUATION BOUNDARY")
    box(slide, "Measured", "Source placement, token use, latency, editability, and image placement on saved benchmark runs.",
        .76, 2.43, 5.72, 2.96, accent=True)
    box(slide, "Still to measure", "Student interest and quiz performance in a paired pilot. Blind quality and time to a usable deck against Claude.",
        6.75, 2.43, 5.82, 2.96)
    fitted_text(slide, "The pilot materials and comparison rubric are ready for data collection.",
                (.76, 5.94, 11.8, .79), 22, color=TEAL, bold=True)
    note(slide, "35 seconds. State the current sample size for participant studies as zero unless the team has collected "
         "new responses. The planned comparison supplies Claude and Deckly with the same original file and rubric.")

    slide = frame(deck, "Deckly makes the teaching decisions inspectable", "DECKLY  /  MID-DEFENSE", dark=True)
    fitted_text(slide, "A question tree you can inspect. An editable deck you can teach from. A benchmark you can reproduce.",
                (.76, 5.03, 11.1, 1.28), 26, minimum=22, color=MINT)
    note(slide, "20 seconds. Close on the editable PowerPoint and the controlled benchmark. Invite questions about source "
         "fidelity, model cost, placement of visuals, and the design of the student pilot.")

    target.parent.mkdir(parents=True, exist_ok=True)
    deck.save(target)


def prepared_examples(target):
    lessons = read(Path(__file__).with_name("mid_defense_lessons.json"))
    for topic, cards in lessons.items():
        scenes = []
        for card in cards:
            sources = card.get("source_ids", [])
            if not sources:
                scenes.append({"layout": "opening", "title": card["title"], "setup": card["setup"]})
                continue
            parts = re.split(r"(?<=[.!?])\s+|\n+", card["text"])
            facts = [Fact(f"authored-{i}", sources[min(i, len(sources) - 1)], text) for i, text in enumerate(parts)]
            scenes.append({
                "layout": "focus", "title": card["title"], "lead": facts[0], "support": facts[1:5],
                "notes": {", ".join(sources): card["text"]},
            })
        payload, _ = render_composition({"pyramid": {"question": cards[0]["title"]}}, scenes)
        name = "Floyd-Warshall" if topic == "floyd" else "Johnson"
        (target / f"{name}-worked-lesson.pptx").write_bytes(payload)
    if (FLOYD / "rules.pptx").exists():
        shutil.copyfile(FLOYD / "rules.pptx", target / "Floyd-Warshall-generated.pptx")
    for label, folder, run in (
        ("Creativity", CREATIVITY, "251e3d1211234feda3576262d7b87360"),
        ("Raising-Funds", FINANCE, "1d20ccf00ec240b7bfcb54a8e6ec4617"),
    ):
        shutil.copyfile(folder / "composition" / run / "rules.pptx", target / f"{label}-generated.pptx")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RUNS / "defense-final" / "Deckly-CS-Mid-Defense.pptx")
    args = parser.parse_args()
    build(args.output)
    prepared_examples(args.output.parent)
    print(args.output)
