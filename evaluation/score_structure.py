"""Source fidelity and question-tree checks that can be scored without another model."""
from collections import Counter, defaultdict
from itertools import combinations

from app.pipeline.check_details import _norm
from app.pipeline.extract import formulas


def score(result, source):
    units, terms, visuals, _ = source
    by_id = {unit["id"]: unit for unit in units}
    occurrences = Counter()
    occurrences_by_slide = defaultdict(set)
    slides_in_order = {}
    plan = _norm(result["plan_text"])
    tree_groups = 0
    node_count = 0
    questions = 0
    depth = 0

    def visit(node, level):
        nonlocal tree_groups, node_count, questions, depth
        depth = max(depth, level)
        node_count += 1
        questions += node["question"].strip().endswith("?")
        tree_groups += bool(node["ids"])
        for uid in node["ids"]:
            occurrences[uid] += 1
            if uid in by_id:
                slide = by_id[uid]["slide"]
                occurrences_by_slide[slide].add(node_count)
                slides_in_order.setdefault(slide, None)
        for child in node["children"]:
            visit(child, level + 1)

    visit(result["pyramid"], 1)
    placed = set(occurrences) & by_id.keys()
    exact_formulas = formulas(units)
    card_visuals = {uid for card in result["slides"] for row in card["content"] for uid in row["visual_ids"]}
    return {
        "source_units": len(by_id),
        "placed_units": len(placed),
        "source_coverage": round(len(placed) / len(by_id), 4),
        "duplicate_ids": sum(count - 1 for count in occurrences.values() if count > 1),
        "unknown_ids": len(occurrences.keys() - by_id.keys()),
        "verbatim_source_units": sum(_norm(unit["text"]) in plan for unit in units),
        "formulas_preserved": sum(_norm(formula) in plan for formula in exact_formulas),
        "formulas_total": len(exact_formulas),
        "defined_terms_preserved": sum(_norm(term).casefold() in plan.casefold() for term in terms),
        "defined_terms_total": len(terms),
        "visuals_preserved": sum(visual["id"] in card_visuals for visual in visuals),
        "visuals_total": len(visuals),
        "study_cards": len(result["slides"]),
        "groups_with_content": tree_groups,
        "tree_nodes": node_count,
        "question_nodes": questions,
        "tree_depth": depth,
        "split_source_slides": sum(len(nodes) > 1 for nodes in occurrences_by_slide.values()),
        "source_order_inversions": sum(first > second for first, second in combinations(slides_in_order, 2)),
        "plan_bytes": len(result["plan_text"].encode("utf-8")),
    }
