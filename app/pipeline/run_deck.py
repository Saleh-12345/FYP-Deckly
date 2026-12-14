"""Run one uploaded deck through extraction, pyramid building, and checks."""
import time

from app import llm
from app.metrics import summarize
from app.pipeline import single_prompt, stepwise
from app.pipeline.check_details import find_missed
from app.pipeline.check_ids import ensure_all_placed
from app.pipeline.extract import extract, units_text
from app.pipeline.slide_plan import write_plan


APPROACHES = {
    "single": single_prompt.build_pyramid,
    "stepwise": stepwise.build_pyramid,
}


class NotBuilt(Exception):
    """Raised when the selected pipeline has not been implemented yet."""


def build_sections(units, approach, stats):
    """Split oversized requests while keeping original unit IDs and order."""
    template = "single.txt" if approach == "single" else "split.txt"
    text = llm.prompt(template, UNITS=units_text(units))
    if not llm.prompt_exceeds_budget(text):
        try:
            return [APPROACHES[approach](units, stats)]
        except llm.PromptTooLarge:
            if not int(llm.os.getenv("LLM_PROMPT_BYTE_BUDGET", "0")) or len(units) == 1:
                raise
    elif len(units) == 1:
        raise llm.PromptTooLarge(
            "A source unit exceeds the configured prompt budget. Increase the budget "
            "or select a provider that can accept the full unit."
        )

    mid = len(units) // 2
    return build_sections(units[:mid], approach, stats) + build_sections(units[mid:], approach, stats)


def make_slides(pyramid, units, visuals):
    """Group lecture content and recognized image text into topic/subtopic slide cards."""
    by_id = {unit["id"]: unit["text"] for unit in units}
    slides, included = [], set()
    visuals_by_id = {visual["id"] for visual in visuals}

    def add_card(node, topic, subtopic):
        ids = [uid for uid in node.get("ids", []) if uid in by_id and uid not in included]
        if not ids:
            return
        included.update(ids)
        content = []
        for uid in ids:
            text = by_id[uid]
            text = text.removeprefix("[Text recognized in image]\n")
            content.append({"text": text, "visual_ids": [uid] if uid in visuals_by_id else []})
        slides.append({
            "topic": topic or "Lecture topics",
            "subtopic": subtopic or "Key ideas",
            "title": str(node.get("question") or "Key idea"),
            "content": content,
        })

    root_question = str(pyramid.get("question") or "Lecture topics")

    def visit(node, topic, subtopic):
        add_card(node, topic, subtopic)
        for child in node.get("children", []):
            visit(child, topic, child.get("question"))

    for topic_node in pyramid.get("children", []):
        topic_question = str(topic_node.get("question") or root_question)
        children = topic_node.get("children", [])
        if children:
            add_card(topic_node, topic_question, "Overview")
            for subtopic_node in children:
                visit(subtopic_node, topic_question, subtopic_node.get("question"))
        else:
            add_card(topic_node, root_question, "Main idea")

    # Keep content visible even if the model and coverage repair both missed it.
    remaining = [unit for unit in units if unit["id"] not in included]
    if remaining:
        slides.append({
            "topic": "More from your lecture",
            "subtopic": "Additional content",
            "title": "What else should you remember?",
            "content": [{
                "text": by_id[unit["id"]].removeprefix("[Text recognized in image]\n"),
                "visual_ids": [unit["id"]] if unit["id"] in visuals_by_id else [],
            } for unit in remaining],
        })
    return slides


def run_deck(path, approach="single", stats=None):
    """Process a PowerPoint deck and return the API's result payload."""
    if approach not in APPROACHES:
        raise NotBuilt(
            f"The '{approach}' method is not built yet. Use Single prompt or Stepwise."
        )

    started = time.time()
    if stats is None:
        stats = {"tokens": 0, "calls": 0, "providers": []}
    try:
        units, terms, visuals, ocr_error = extract(path, with_visuals=True)
    except Exception as exc:
        raise ValueError(
            "Could not read this file. Is it a valid .pptx? ("
            + type(exc).__name__
            + ")"
        ) from exc

    if not units:
        raise ValueError("No slides found in this file.")

    sections = build_sections(units, approach, stats)
    if any(not isinstance(section, dict) for section in sections):
        raise ValueError("The model returned an unusable pyramid. Try again.")
    pyramid = sections[0] if len(sections) == 1 else {
        "question": "What are the main ideas in this lecture?",
        "ids": [],
        "children": sections,
    }

    pyramid, missing = ensure_all_placed(pyramid, units, stats)
    plan = write_plan(pyramid, units, stats)
    slides = make_slides(pyramid, units, visuals)

    return {
        "ids": [unit["id"] for unit in units],
        "missing": missing,
        "details_missed": find_missed(units, terms, plan),
        "pyramid": pyramid,
        "plan_text": plan,
        "slides": slides,
        "visuals": visuals,
        "ocr_warning": ocr_error,
        "meta": {
            "metrics": summarize(stats, time.time() - started),
            "approach": approach,
            "provider": "+".join(stats["providers"]) or "none",
            "tokens": stats["tokens"],
            "calls": stats["calls"],
            "seconds": round(time.time() - started, 1),
        },
    }
