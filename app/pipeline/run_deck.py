"""Run one uploaded deck through extraction, pyramid building, and checks."""
import json
import time
from pathlib import Path

from app import llm
from app.metrics import measure, summarize
from app.pipeline import hybrid, single_prompt, stepwise
from app.pipeline.check_details import find_missed
from app.pipeline.check_ids import ensure_all_placed
from app.pipeline.curiosity import focus_questions
from app.pipeline.extract import extract, units_text
from app.pipeline.slide_plan import write_plan


APPROACHES = {
    "single": single_prompt.build_pyramid,
    "stepwise": stepwise.build_pyramid,
    "hybrid": hybrid.build_pyramid,
    "embedding": hybrid.build_embedding_pyramid,
    "retrieval": hybrid.build_retrieval_pyramid,
    "local": hybrid.build_local_pyramid,
}
BASELINES = {"single": "single.txt", "stepwise": "split.txt"}


class NotBuilt(Exception):
    """Raised when the selected method is unavailable."""


def validate_method(approach):
    if approach not in APPROACHES:
        raise NotBuilt(f"Unknown method '{approach}'. Choose one of: {', '.join(APPROACHES)}.")


def build_sections(units, approach, stats):
    """Split oversized requests while keeping original unit IDs and order."""
    try:
        if approach in BASELINES:
            text = llm.prompt(BASELINES[approach], UNITS=units_text(units))
            if llm.prompt_exceeds_budget(text):
                raise llm.PromptTooLarge("The source exceeds the configured prompt budget.")
        return [APPROACHES[approach](units, stats)]
    except llm.PromptTooLarge:
        if not int(llm.os.getenv("LLM_PROMPT_BYTE_BUDGET", "0")) or len(units) == 1:
            raise
    mid = len(units) // 2
    if approach not in BASELINES:
        boundaries = [i for i in range(1, len(units)) if units[i - 1]["slide"] != units[i]["slide"]]
        if not boundaries:
            raise llm.PromptTooLarge("A single slide's group description exceeds the prompt budget.")
        mid = min(boundaries, key=lambda i: abs(i - mid))
    return build_sections(units[:mid], approach, stats) + build_sections(units[mid:], approach, stats)


def make_slides(pyramid, units, visuals, formatted_content=None):
    """Group source text and captioned visuals into ordered topic/subtopic slide cards."""
    by_id = {unit["id"]: unit["text"] for unit in units}
    slides, included = [], set()
    visuals_by_id = {visual["id"] for visual in visuals}
    formatted_content = formatted_content or {}

    def display_text(uid):
        text = by_id[uid].removeprefix("[Text recognized in image]\n")
        if (uid in visuals_by_id and text.startswith("[Image or diagram on slide ")
                and text.endswith("; visual preserved.]")):
            return ""
        return text

    def add_card(node, topic, subtopic):
        ids = [uid for uid in node.get("ids", []) if uid in by_id and uid not in included]
        if not ids:
            return
        included.update(ids)
        content = []
        for uid in ids:
            has_visual = uid in visuals_by_id
            formatting = formatted_content.get(uid, {})
            content.append({
                "source_id": uid,
                "heading": formatting.get("heading", ""),
                "text": display_text(uid),
                "visual_ids": [uid] if has_visual else [],
                "visual_caption": formatting.get("visual_caption", ""),
            })
        slides.append({
            "topic": topic or "Lecture topics",
            "subtopic": subtopic or "Key ideas",
            "title": str(node.get("question") or "Key idea"),
            "content": content,
        })

    root_question = str(pyramid.get("question") or "Lecture topics")
    add_card(pyramid, root_question, "Overview")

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
                "text": display_text(unit["id"]),
                "visual_ids": [unit["id"]] if unit["id"] in visuals_by_id else [],
                "source_id": unit["id"],
                "heading": formatted_content.get(unit["id"], {}).get("heading", ""),
                "visual_caption": formatted_content.get(unit["id"], {}).get("visual_caption", ""),
            } for unit in remaining],
        })
    return slides


def format_slide_content(slides, units, visuals, stats):
    """Generate concise content headings and evidence-based captions for visuals."""
    units_by_id = {unit["id"]: unit for unit in units}
    units_by_slide = {}
    for unit in units:
        units_by_slide.setdefault(unit["slide"], []).append(unit)
    visuals_by_id = {visual["id"]: visual for visual in visuals}
    evidence = []
    for slide in slides:
        for item in slide["content"]:
            uid = item["source_id"]
            unit = units_by_id[uid]
            visual = visuals_by_id.get(uid, {})
            text = unit["text"].removeprefix("[Text recognized in image]\n")
            if uid in visuals_by_id and text.startswith("[Image or diagram on slide "):
                text = ""
            related_text = [
                source["text"].removeprefix("[Text recognized in image]\n")
                for source in units_by_slide.get(unit["slide"], [])
                if source.get("id") != uid and not source["text"].startswith("[")
            ]
            evidence.append({
                "id": uid,
                "topic": slide["topic"],
                "slide_title": slide["title"],
                "source_text": text[:900],
                "nearby_text": " ".join(related_text)[:240],
                "recognized_image_text": visual.get("ocr_text", "")[:360],
                "has_visual": uid in visuals_by_id,
            })

    formatted = {}
    with measure(stats, "slide_content_formatting"):
        for start in range(0, len(evidence), 20):
            batch = evidence[start:start + 20]
            prompt = llm.prompt("slide_content_format.txt", ITEMS=json.dumps(batch, ensure_ascii=False))
            requested = {item["id"]: item["has_visual"] for item in batch}

            def valid_format(value):
                entries = value.get("items") if isinstance(value, dict) else None
                if not isinstance(entries, list) or len(entries) != len(requested):
                    return False
                returned = {item.get("id"): item for item in entries if isinstance(item, dict)}
                if set(returned) != set(requested):
                    return False
                for uid, has_visual in requested.items():
                    entry = returned[uid]
                    if not isinstance(entry.get("heading"), str) or not entry["heading"].strip():
                        return False
                    if has_visual and (
                        not isinstance(entry.get("visual_caption"), str)
                        or not entry["visual_caption"].strip()
                    ):
                        return False
                return True

            result = llm.ask_json(prompt, "small", stats, validate=valid_format)
            for entry in result["items"]:
                formatted[entry["id"]] = {
                    "heading": entry["heading"].strip(),
                    "visual_caption": entry.get("visual_caption", "").strip(),
                }
    return formatted


def run_deck(path, approach="single", stats=None, *, planner=None):
    """Process a PowerPoint deck and return the API's result payload."""
    validate_method(approach)
    if stats is None:
        stats = {}
    started = time.perf_counter()
    with measure(stats, "extraction"):
        try:
            source = extract(path, with_visuals=True)
        except Exception as exc:
            extension = Path(path).suffix.lower() or "document"
            raise ValueError(f"Could not read this {extension} file ({type(exc).__name__}): {exc}") from exc
    return run_extracted(source, approach, stats, planner=planner, started=started)


def run_extracted(source, approach, stats, *, planner=None, started=None):
    """Run a method on the same extracted source shared by all benchmark candidates."""
    validate_method(approach)
    if planner not in (None, "local", "llm"):
        raise ValueError("Choose the local or llm planner.")
    if approach == "local" and planner == "llm":
        raise ValueError("Local-only uses the local planner.")
    planner = planner or ("llm" if approach in BASELINES else "local")
    if started is None:
        started = time.perf_counter()
    units, terms, visuals, ocr_error = source
    if not units:
        raise ValueError("No slides found in this file.")

    with measure(stats, "question_tree"):
        sections = build_sections(units, approach, stats)
        pyramid = sections[0] if len(sections) == 1 else {
            "question": "What are the main ideas in this lecture?",
            "ids": [],
            "children": sections,
        }
    with measure(stats, "coverage_validation"):
        pyramid, missing = ensure_all_placed(pyramid, units, stats, tries=0 if approach == "local" else 3)
        pyramid = focus_questions(pyramid, units)
    with measure(stats, "slide_plan"):
        plan = write_plan(pyramid, units, stats, planner)
    with measure(stats, "slide_cards_and_fidelity_checks"):
        slides = make_slides(pyramid, units, visuals)
        formatted = format_slide_content(slides, units, visuals, stats) if approach != "local" else {}
        if formatted:
            slides = make_slides(pyramid, units, visuals, formatted)
        details_missed = find_missed(units, terms, plan)
    stats.pop("failed_stage", None)
    seconds = time.perf_counter() - started

    return {
        "ids": [unit["id"] for unit in units],
        "missing": missing,
        "details_missed": details_missed,
        "pyramid": pyramid,
        "plan_text": plan,
        "slides": slides,
        "visuals": visuals,
        "ocr_warning": ocr_error,
        "meta": {
            "metrics": summarize(stats, seconds),
            "approach": approach,
            "question_style": "curiosity",
            "provider": "+".join(stats.get("providers", [])) or "none",
            "tokens": stats.get("tokens", 0),
            "calls": stats.get("calls", 0),
            "seconds": round(seconds, 1),
        },
    }
