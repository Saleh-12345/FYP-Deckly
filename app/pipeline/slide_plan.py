"""Pyramid -> text slide plan. Falls back to a plan written in code if the model fails."""
import json
import re

from app import llm
from app.pipeline.extract import units_text
from app.pipeline.slide_cards import make_slides
from app.slide_composition import compose, lesson_cards


def plan_in_code(pyramid, units, lesson=None):
    if lesson is None:
        lesson, _ = compose({"pyramid": pyramid, "slides": make_slides(pyramid, units, [])}, "rules", {})
    lines = []
    for number, (card, scene) in enumerate(zip(lesson_cards(lesson), lesson), 1):
        lines.append(f"Slide {number} · {card['title']}")
        if card.get("setup"):
            lines.append("Think first: " + card["setup"])
        if card.get("question"):
            lines.append(card["question"])
        for item in card["content"]:
            body = item["text"] or "Source visual"
            if item.get("label"):
                body = f"{item['label']}: {body}"
            references = " ".join(f"[{uid}]" for uid in item.get("source_ids", [item["source_id"]]))
            lines.append(f"{references} {body}")
        if notes := scene.get("notes"):
            lines.append("Source references: " + ", ".join(f"[{uid}]" for uid in notes))
            displayed = "\n".join(item["text"] for item in card["content"])
            omitted = [text for text in notes.values() if text and any(
                line.strip() not in displayed for line in text.splitlines() if line.strip()
            )]
            if omitted:
                lines.append("Speaker notes:")
                lines.extend(omitted)
        lines.append("")
    return "\n".join(lines).strip()


def write_plan(pyramid, units, stats, planner="llm", *, lesson=None):
    by_id = {u["id"]: u["text"] for u in units}
    stats["planner"] = planner
    if planner == "local":
        return plan_in_code(pyramid, units, lesson)
    text = llm.prompt("plan.txt", PYRAMID=json.dumps(pyramid, ensure_ascii=False, indent=1), UNITS=units_text(units))
    try:
        if llm.prompt_exceeds_budget(text):
            raise llm.PromptTooLarge("The slide-plan prompt exceeds the configured budget.")
        plan = llm.ask_text(text, "deck", stats).strip()
    except (llm.ProviderUnavailable, llm.ModelMismatch):
        raise
    except llm.LLMError as exc:
        stats["planner"] = "local"
        stats["planner_fallback"] = str(exc)
        return plan_in_code(pyramid, units, lesson)
    mentioned = set(re.findall(r"S\d+\.\d+", plan))
    lost = [i for i in by_id if i not in mentioned]
    if lost:  # the model skipped some placed units: copy them in from the source
        plan += "\n\nNot covered by the plan above (copied from the source):\n" + "\n".join(f"[{i}] {by_id[i]}" for i in lost)
    return plan
