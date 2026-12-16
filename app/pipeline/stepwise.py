"""Baseline 2: split into groups first, then build the layer above them (separate, smaller calls)."""
from app import llm
from app.metrics import measure
from app.pipeline.check_ids import items
from app.pipeline.curiosity import opening
from app.pipeline.extract import units_text


def build_pyramid(units, stats):
    with measure(stats, "model_grouping"):
        split = llm.ask_json(llm.prompt("split.txt", UNITS=units_text(units)), "deck", stats,
                             validate=lambda value: isinstance(value, dict) and any(
                                 isinstance(group, dict) for group in items(value.get("groups"))))
    groups = [g for g in items(split.get("groups")) if isinstance(g, dict)]
    nodes = [{"question": str(g.get("question") or "(untitled)"), "ids": g.get("ids") or [], "children": []} for g in groups]

    listing = "\n".join(f"{i}: {n['question']}" for i, n in enumerate(nodes))
    text = llm.prompt("layer.txt", GROUPS=listing)
    question, setup = opening(units)
    flat = {"question": question, "setup": setup, "ids": [], "children": nodes}
    try:
        with measure(stats, "model_hierarchy"):
            if llm.prompt_exceeds_budget(text):
                # The groups themselves still form a usable tree.
                return flat
            layer = llm.ask_json(text, "small", stats, validate=lambda value: (
                isinstance(value, dict) and isinstance(value.get("question"), str)))
    except llm.PromptTooLarge:
        return flat

    used, children = set(), []
    for c in items(layer.get("children")):
        if not isinstance(c, dict):
            continue
        idx = list(dict.fromkeys(i for i in items(c.get("groups"))
                                 if type(i) is int and 0 <= i < len(nodes) and i not in used))
        used.update(idx)
        if idx:
            children.append({"question": str(c.get("question") or "(untitled)"), "ids": [], "children": [nodes[i] for i in idx]})
    children += [n for i, n in enumerate(nodes) if i not in used]  # groups the model forgot are kept as they are
    return {"question": str(layer.get("question") or question), "setup": layer.get("setup"),
            "ids": [], "children": children}
