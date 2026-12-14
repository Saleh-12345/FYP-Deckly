"""Baseline 2: split into groups first, then build the layer above them (separate, smaller calls)."""
from app import llm
from app.pipeline.extract import units_text


def build_pyramid(units, stats):
    split = llm.ask_json(llm.prompt("split.txt", UNITS=units_text(units)), "deck", stats)
    groups = [g for g in (split.get("groups") or []) if isinstance(g, dict)]
    if not groups:
        raise llm.LLMError("The split step returned no groups. Try again.")
    nodes = [{"question": str(g.get("question") or "(untitled)"), "ids": g.get("ids") or [], "children": []} for g in groups]

    listing = "\n".join(f"{i}: {n['question']}" for i, n in enumerate(nodes))
    text = llm.prompt("layer.txt", GROUPS=listing)
    if llm.prompt_exceeds_budget(text):
        return {"question": "What are the main ideas in this section?", "ids": [], "children": nodes}
    try:
        layer = llm.ask_json(text, "small", stats)
    except llm.PromptTooLarge:
        return {"question": "What are the main ideas in this section?", "ids": [], "children": nodes}

    used, children = set(), []
    for c in layer.get("children") or []:
        idx = [i for i in (c.get("groups") or []) if isinstance(i, int) and 0 <= i < len(nodes) and i not in used]
        used.update(idx)
        if idx:
            children.append({"question": str(c.get("question") or "(untitled)"), "ids": [], "children": [nodes[i] for i in idx]})
    children += [n for i, n in enumerate(nodes) if i not in used]  # groups the model forgot are kept as they are
    return {"question": str(layer.get("question") or "(untitled)"), "ids": [], "children": children}
