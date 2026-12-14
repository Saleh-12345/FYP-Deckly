"""The completeness guarantee, in code: every slide unit ID must be placed in the pyramid."""
from app import llm
from app.pipeline.extract import units_text


def placed(node):
    ids = set(node["ids"])
    for c in node["children"]:
        ids |= placed(c)
    return ids


def clean(node, valid):
    """Make the model's tree safe: right keys, no invented IDs."""
    node["question"] = str(node.get("question") or "(untitled)")
    node["ids"] = [i for i in (node.get("ids") or []) if isinstance(i, str) and i in valid]
    node["children"] = [clean(c, valid) for c in (node.get("children") or []) if isinstance(c, dict)]
    return node


def _all_nodes(node):
    yield node
    for c in node["children"]:
        yield from _all_nodes(c)


def ensure_all_placed(pyramid, units, stats, tries=3):
    """Returns (pyramid, missing_ids). Re-asks the model about missing IDs, up to `tries` times.
    Anything still missing is reported, never silently dropped or silently invented."""
    if "question" not in pyramid and len(pyramid) == 1 and isinstance(next(iter(pyramid.values())), dict):
        pyramid = next(iter(pyramid.values()))  # model wrapped the tree in one extra key
    valid = {u["id"] for u in units}
    pyramid = clean(pyramid, valid)
    for _ in range(tries):
        have = placed(pyramid)
        missing = [u for u in units if u["id"] not in have]
        if not missing:
            break
        nodes = {n["question"].strip().lower(): n for n in _all_nodes(pyramid)}
        try:
            text = llm.prompt("fix.txt", QUESTIONS="\n".join(n["question"] for n in nodes.values()), UNITS=units_text(missing))
            if llm.prompt_exceeds_budget(text):
                break
            mapping = llm.ask_json(text, "small", stats)
        except (llm.LLMError, OSError):
            break
        for uid, question in (mapping.items() if isinstance(mapping, dict) else []):
            node = nodes.get(str(question).strip().lower())
            if node and uid in valid and uid not in node["ids"]:
                node["ids"].append(uid)
    have = placed(pyramid)
    return pyramid, [u["id"] for u in units if u["id"] not in have]
