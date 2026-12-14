"""Pyramid -> text slide plan. Falls back to a plan written in code if the model fails."""
import json
import re

from app import llm
from app.pipeline.check_ids import placed
from app.pipeline.extract import units_text


def plan_in_code(pyramid, by_id):
    lines, count = [], [0]

    def walk(node):
        count[0] += 1
        lines.append(f"Slide {count[0]}: {node['question']}")
        if node["children"]:
            lines.append("Pause and guess: try answering this question before the next slides.")
        if node["ids"]:
            lines.append("Content:")
            lines.extend(by_id[i] for i in node["ids"])
            lines.append("Covers: " + ", ".join(node["ids"]))
        lines.append("")
        for c in node["children"]:
            walk(c)

    walk(pyramid)
    missing = by_id.keys() - placed(pyramid)
    if missing:
        lines.append("Additional source content:")
        lines.extend(f"[{uid}] {text}" for uid, text in by_id.items() if uid in missing)
    return "\n".join(lines).strip()


def write_plan(pyramid, units, stats):
    by_id = {u["id"]: u["text"] for u in units}
    text = llm.prompt("plan.txt", PYRAMID=json.dumps(pyramid, ensure_ascii=False, indent=1), UNITS=units_text(units))
    if llm.prompt_exceeds_budget(text):
        return plan_in_code(pyramid, by_id)
    try:
        plan = llm.ask_text(text, "deck", stats).strip()
    except llm.LLMError:
        return plan_in_code(pyramid, by_id)
    mentioned = set(re.findall(r"S\d+\.\d+", plan))
    lost = [i for i in sorted(placed(pyramid)) if i not in mentioned]
    if lost:  # the model skipped some placed units: copy them in from the source
        plan += "\n\nNot covered by the plan above (copied from the source):\n" + "\n".join(f"[{i}] {by_id[i]}" for i in lost)
    return plan
