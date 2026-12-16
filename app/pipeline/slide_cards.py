"""Group original source units under their assigned questions."""

def make_slides(pyramid, units, visuals):
    """Group lecture content and recognized image text into topic/subtopic slide cards."""
    by_id = {unit["id"]: unit["text"] for unit in units}
    titles = {unit["id"]: unit.get("title", "") for unit in units}
    slides, included = [opening_card(pyramid)], set()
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
            content.append({"text": text, "source_id": uid, "source_title": titles[uid],
                            "visual_ids": [uid] if uid in visuals_by_id else []})
        slides.append({
            "topic": topic or "Lecture topics",
            "subtopic": subtopic or "Key ideas",
            "title": str(node.get("question") or "Key idea"),
            "question": str(node.get("question") or ""),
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
            "kind": "appendix",
            "topic": "More from your lecture",
            "subtopic": "Additional content",
            "title": "What else should you remember?",
            "content": [{
                "text": by_id[unit["id"]].removeprefix("[Text recognized in image]\n"),
                "source_id": unit["id"], "source_title": titles[unit["id"]],
                "visual_ids": [unit["id"]] if unit["id"] in visuals_by_id else [],
            } for unit in remaining],
        })
    return slides


def opening_card(pyramid):
    return {"kind": "opening", "title": pyramid["question"], "setup": pyramid.get("setup"), "content": []}


def study_slides(result):
    """Restore the opening slide for results saved before it was rendered as a card."""
    slides = result.get("slides") or []
    pyramid = result.get("pyramid")
    if slides and slides[0].get("kind") != "opening" and pyramid and pyramid.get("question"):
        return [opening_card(pyramid), *slides]
    return slides
