"""The completeness guarantee, in code: every slide unit ID must be placed in the pyramid."""
import re

from app import llm
from app.pipeline.extract import units_text


def placed(node):
    ids = set(node["ids"])
    for c in node["children"]:
        ids |= placed(c)
    return ids


def items(value):
    return value if isinstance(value, list) else []


def tree_object(value):
    if isinstance(value, dict) and len(value) == 1 and "question" not in value:
        child = next(iter(value.values()))
        if isinstance(child, dict):
            return child
    return value


def is_tree(value):
    node = tree_object(value)
    return (isinstance(node, dict) and isinstance(node.get("question"), str)
            and bool(node["question"].strip())
            and (bool(items(node.get("ids"))) or any(isinstance(c, dict) for c in items(node.get("children")))))


def clean(node, valid, seen, counts):
    """Keep the first occurrence of each source ID and discard invented IDs."""
    ids = []
    for uid in items(node.get("ids")):
        if not isinstance(uid, str) or uid not in valid:
            counts["invalid_ids"] += 1
        elif uid in seen:
            counts["duplicate_ids"] += 1
        else:
            seen.add(uid)
            ids.append(uid)
    cleaned = {
        "question": str(node.get("question") or "(untitled)").strip(),
        "ids": ids,
        "children": [clean(c, valid, seen, counts) for c in items(node.get("children")) if isinstance(c, dict)],
    }
    setup = node.get("setup")
    if isinstance(setup, str) and setup.strip():
        setup = " ".join(setup.split())
        if len(setup) > 280:
            setup = next((line for line in re.split(r"(?<=[.!?])\s+", setup) if len(line) <= 280), "")
        if setup:
            cleaned["setup"] = setup
    return cleaned


def _all_nodes(node):
    yield node
    for c in node["children"]:
        yield from _all_nodes(c)


def ensure_all_placed(pyramid, units, stats, tries=3):
    """Returns (pyramid, missing_ids). Re-asks the model about missing IDs, up to `tries` times.
    Anything still missing is reported, never silently dropped or silently invented."""
    valid = {u["id"] for u in units}
    have = set()
    counts = {"invalid_ids": 0, "duplicate_ids": 0, "repaired_ids": 0}
    pyramid = clean(tree_object(pyramid), valid, have, counts)
    for _ in range(tries):
        missing = [u for u in units if u["id"] not in have]
        if not missing:
            break
        nodes = {n["question"].strip().lower(): n for n in _all_nodes(pyramid)}
        try:
            text = llm.prompt("fix.txt", QUESTIONS="\n".join(n["question"] for n in nodes.values()), UNITS=units_text(missing))
            if llm.prompt_exceeds_budget(text):
                break
            mapping = llm.ask_json(text, "small", stats)
        except (llm.ProviderUnavailable, llm.ModelMismatch):
            raise
        except (llm.LLMError, OSError):
            break
        before = len(have)
        for uid, question in (mapping.items() if isinstance(mapping, dict) else []):
            node = nodes.get(str(question).strip().lower())
            if node and uid in valid and uid not in have:
                node["ids"].append(uid)
                have.add(uid)
        if len(have) == before:
            break
        counts["repaired_ids"] += len(have) - before
    stats["coverage_cleanup"] = counts
    return pyramid, [u["id"] for u in units if u["id"] not in have]
