"""Render saved study cards as editable PowerPoint slides."""

import base64
import re
import textwrap
from io import BytesIO
from pathlib import Path

from fastapi.responses import Response
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

from app.pipeline.run_deck import study_slides
from app.presentation_layout import LINE, MUTED as SLATE, ON_DARK, TEAL, TEAL_LIGHT, WHITE, fitted_text, frame, rect
from app.slide_composition import (CODE_LINES_PER_SLIDE, LESSON_LABELS, PROSE_CHARS_PER_SLIDE,
                                   PROSE_WORDS_PER_SLIDE, compose, source_position, visible_body)


INK = RGBColor.from_string("2B1D12")
MUTED = RGBColor.from_string("7A6653")
PAPER = RGBColor.from_string("FFFBF4")
ACCENT = RGBColor.from_string("A9430B")
LINES_PER_SLIDE = 10


def _text(slide, text, x, y, width, height, size, color=INK, bold=False):
    frame = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(height)).text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.word_wrap = True
    frame.text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    for paragraph in frame.paragraphs:
        paragraph.font.name = "Arial"
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = color
        paragraph.space_after = Pt(0)
        paragraph.line_spacing = Pt(size * 1.24)


def _slide(deck, title, label, source_label="", *, opening=False):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = PAPER
    _text(slide, label, 0.75, 0.44, 11.8, 0.3, 12, ACCENT, True)
    title_limit = 190 if opening else 130
    displayed = textwrap.shorten(title, width=title_limit, placeholder="…")
    _text(slide, displayed, 0.75, 1.16 if opening else 0.93, 11.8, 2.25 if opening else 1.05,
          (36 if len(title) < 100 else 30) if opening else 25, bold=True)
    footer = f"{source_label}   ·   {len(deck.slides)}" if source_label else str(len(deck.slides))
    _text(slide, footer, 0.75, 7.0, 11.8, 0.25, 11, MUTED)
    slide.notes_slide.notes_text_frame.text = title
    return slide


def _text_pages(content):
    lines, sources = [], set()
    for item in content:
        text = item.get("text", "")
        item_sources = item.get("source_ids") or ([item["source_id"]] if item.get("source_id") else [])
        if not text:
            continue
        if lines and len(lines) < LINES_PER_SLIDE - 1:
            lines.append("")
        for paragraph in text.splitlines():
            wrapped = textwrap.wrap(paragraph, width=82, break_on_hyphens=False) or [""]
            for line in wrapped:
                if len(lines) == LINES_PER_SLIDE:
                    yield "\n".join(lines), sorted(sources)
                    lines, sources = [], set()
                lines.append(line)
                sources.update(item_sources)
    if lines:
        yield "\n".join(lines), sorted(sources)


def _add_image(slide, visual):
    try:
        encoded = visual["data_url"].split(",", 1)[1]
        with Image.open(BytesIO(base64.b64decode(encoded, validate=True))) as image:
            width, height = image.size
            stream = BytesIO()
            image.convert("RGBA").save(stream, format="PNG")
        stream.seek(0)
    except (IndexError, KeyError, OSError, ValueError):
        # The source reference remains visible when PowerPoint cannot embed an image.
        _text(slide, "Open the original source to view this image.", 0.75, 2.3, 11.8, 0.6, 19)
        return
    max_width, max_height = 11.7, 4.55
    scale = min(max_width / width, max_height / height)
    slide.shapes.add_picture(stream, Inches((13.333 - width * scale) / 2), Inches(2.08),
                             width=Inches(width * scale), height=Inches(height * scale))


def _new_deck(result):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    deck.core_properties.title = (result.get("pyramid") or {}).get("question") or "Study slides"
    return deck


def _picture(slide, stream, aspect, box, uid):
    left, top, width, height = box
    fitted_width = min(width, height * aspect)
    fitted_height = fitted_width / aspect
    picture = slide.shapes.add_picture(stream, Inches(left + (width - fitted_width) / 2),
                                       Inches(top + (height - fitted_height) / 2),
                                       width=Inches(fitted_width), height=Inches(fitted_height))
    picture.name = f"Source visual {uid}"
    out_of_bounds = (picture.left < Inches(left) - 1 or picture.top < Inches(top) - 1
                     or picture.left + picture.width > Inches(left + width) + 1
                     or picture.top + picture.height > Inches(top + height) + 1)
    return {"image_id": uid, "width_inches": round(picture.width / Inches(1), 3),
            "height_inches": round(picture.height / Inches(1), 3),
            "aspect_error": round(abs(picture.width / picture.height / aspect - 1), 6),
            "outside_image_region": out_of_bounds}


def _visual_scene(deck, scene):
    visual = scene["visual"]
    caption = scene["caption"]
    uid = visual["id"]
    lead = scene.get("lead")
    support = scene.get("support", [])
    evidence = list(dict.fromkeys(fact for fact in [lead, caption, *support] if fact))
    references = list(dict.fromkeys([uid, *(fact.source for fact in evidence)]))
    slide = frame(deck, scene["title"], "Reference visual" if scene.get("appendix") else "Source visual",
                  f"Source · {', '.join(references)}", has_prompt=bool(scene.get("question")))
    _question(slide, scene)
    try:
        blob = base64.b64decode(visual["data_url"].split(",", 1)[1], validate=True)
        with Image.open(BytesIO(blob)) as image:
            width, height = image.size
            if image.format in {"PNG", "JPEG"}:
                stream = BytesIO(blob)
            else:
                stream = BytesIO()
                image.convert("RGBA").save(stream, format="PNG")
                stream.seek(0)
    except (IndexError, KeyError, OSError, ValueError, Image.DecompressionBombError):
        _text(slide, "This image could not be embedded. Refer to the source slide.", 0.75, 2.3, 11.8, 0.7, 19)
        return slide, {"image_id": uid, "embedded": False}
    aspect = width / height
    side_by_side = bool(evidence) and aspect < 1.85
    used = []
    if side_by_side:
        rect(slide, (.76, 2.28, 4.22, 4.35), WHITE, LINE, rounded=True)
        rect(slide, (5.25, 2.28, 7.32, 4.35), WHITE, LINE, rounded=True)
        box = (5.48, 2.48, 6.86, 3.95)
        used = evidence[:3]
        for index, fact in enumerate(used):
            fitted_text(slide, fact.text, (1.05, 2.53 + index * 1.26, 3.63, 1.18),
                        20 if index == 0 else 17, minimum=14, bold=index == 0)
    elif evidence:
        rect(slide, (.76, 2.28, 11.81, 3.00), WHITE, LINE, rounded=True)
        rect(slide, (.76, 5.39, 11.81, 1.25), TEAL_LIGHT, rounded=True)
        box = (1.0, 2.45, 11.33, 2.66)
        used = evidence[:2]
        for index, fact in enumerate(used):
            fitted_text(slide, fact.text, (1.04, 5.50 + index * .54, 11.22, .52), 16, minimum=13,
                        color=TEAL, bold=index == 0)
    else:
        rect(slide, (.76, 2.28, 11.81, 4.35), WHITE, LINE, rounded=True)
        box = (1.0, 2.49, 11.33, 3.93)
    receipt = _picture(slide, stream, aspect, box, uid)
    return slide, {**receipt, "embedded": True, "caption_source": caption.source if caption in used else None,
                   "evidence_sources": list(dict.fromkeys(fact.source for fact in used)),
                   "placement": "beside" if side_by_side else "above" if used else "full"}


def _question(slide, scene):
    if scene.get("question"):
        fitted_text(slide, scene["question"], (.76, 1.96, 11.8, .33), 15, minimum=12, color=TEAL)


def _lesson_scene(deck, scene):
    facts = [fact for fact in scene["facts"] if fact.text != scene["title"]]
    ids = list(dict.fromkeys(uid for fact in scene["facts"] for uid in fact.sources))
    title_ids = [uid for uid, value in scene.get("notes", {}).items() if value.strip() == scene["title"]]
    references = list(dict.fromkeys([*title_ids, *ids]))
    label = "Reference" if scene.get("appendix") else LESSON_LABELS[scene["role"]]
    slide = frame(deck, scene["title"], label, f"Source · {', '.join(references)}",
                  has_prompt=bool(scene.get("question")))
    _question(slide, scene)
    if not facts:
        return slide, ids
    if scene.get("comparison"):
        for index, fact in enumerate(facts[:2]):
            x = .76 + 6 * index
            rect(slide, (x, 2.55, 5.76, 2.05), WHITE, LINE, rounded=True)
            _lesson_block(slide, fact, x + .28, 2.88, 5.2, 1.42)
        if len(facts) > 2:
            rect(slide, (.76, 4.87, 11.76, 1.47), TEAL_LIGHT, rounded=True)
            _lesson_block(slide, facts[2], 1.04, 5.08, 11.15, 1.05)
        return slide, ids
    if len(facts) == 1 and facts[0].kind == "code":
        rect(slide, (.76, 2.40, 11.81, 4.2), WHITE, LINE, rounded=True)
        fitted_text(slide, facts[0].text, (1.04, 2.70, 11.25, 3.65), 23, minimum=19, font_name="Liberation Mono")
        return slide, ids
    heights = [1.65 if fact.label or len(fact.text) > 100 else .98 for fact in facts]
    scale = min(1, (3.93 - .12 * (len(facts) - 1)) / sum(heights))
    top = 2.47
    for fact, height in zip(facts, heights):
        height *= scale
        if fact.kind == "equation":
            rect(slide, (.76, top, 11.81, height), TEAL_LIGHT, rounded=True)
        _lesson_block(slide, fact, 1.03, top + .10, 11.21, height - .17)
        top += height + .12
    return slide, ids


def _lesson_block(slide, fact, x, top, width, height):
    if fact.label:
        fitted_text(slide, fact.label, (x, top, width, .30), 14, minimum=12, color=SLATE, bold=True)
        top += .34
        height -= .34
    equation = fact.kind == "equation"
    fitted_text(slide, fact.text, (x, top, width, height), 28 if equation else 24,
                minimum=19, color=TEAL if equation else "192842", bold=equation)


def _teaching_scene(deck, scene):
    facts = [scene["lead"], *scene["support"]]
    ids = list(dict.fromkeys(fact.source for fact in facts))
    label = "Reference" if scene.get("appendix") else "Key idea"
    slide = frame(deck, scene["title"], label, f"Source · {', '.join(ids)}")
    rect(slide, (.76, 2.22, 11.81, 1.02), TEAL_LIGHT, rounded=True)
    fitted_text(slide, scene["lead"].text, (1.04, 2.38, 11.25, .72), 25, minimum=19, color=TEAL, bold=True)
    if scene["layout"] == "columns":
        for left in (.76, 6.82):
            rect(slide, (left, 3.45, 5.75, 3.10), WHITE, LINE, rounded=True)
        for index, fact in enumerate(scene["support"]):
            left = 1.04 if index < 2 else 7.10
            fitted_text(slide, fact.text, (left, 3.70 + (index % 2) * 1.34, 5.19, 1.14), 19, minimum=15)
    else:
        for index, fact in enumerate(scene["support"]):
            top = 3.55 + index * .79
            rect(slide, (.86, top + .13, .075, .075), TEAL)
            fitted_text(slide, fact.text, (1.10, top, 11.22, .67), 20, minimum=16)
    return slide, ids


def render_composition(result, scenes):
    deck = _new_deck(result)
    notes_ids, visible_ids, image_receipts = set(), set(), []
    for scene in scenes:
        layout = scene["layout"]
        if layout == "opening":
            slide = frame(deck, scene["title"], "Think first", dark=True)
            setup = scene.get("setup") or "Take a moment to consider your answer before continuing."
            fitted_text(slide, setup, (.76, 5.02, 11.15, 1.55), 25, minimum=20, color=ON_DARK)
        elif layout == "lesson":
            slide, ids = _lesson_scene(deck, scene)
            visible_ids.update(ids)
        elif layout == "visual":
            slide, receipt = _visual_scene(deck, scene)
            image_receipts.append(receipt)
            if receipt["embedded"]:
                visible_ids.add(receipt["image_id"])
                visible_ids.update(receipt["evidence_sources"])
        else:
            slide, ids = _teaching_scene(deck, scene)
            visible_ids.update(ids)
        if notes := scene.get("notes"):
            notes_ids.update(notes)
            notes_frame = slide.notes_slide.notes_text_frame
            notes_frame.text += "\n\nOriginal source\n" + "\n\n".join(f"[{uid}]\n{text}" for uid, text in notes.items())
        if scene.get("presenter_notes"):
            slide.notes_slide.notes_text_frame.text += "\n\n" + scene["presenter_notes"]
        if scene.get("original_question") and scene["original_question"] != scene["title"]:
            slide.notes_slide.notes_text_frame.text += "\n\nQuestion in the source plan\n" + scene["original_question"]
    output = BytesIO()
    deck.save(output)
    source = set(result.get("ids") or notes_ids)
    embedded = [receipt for receipt in image_receipts if receipt["embedded"]]
    prose = []
    code_lines = []
    for scene in scenes:
        if scene["layout"] != "lesson":
            continue
        facts = [fact for fact in scene["facts"] if fact.text != scene["title"]]
        if any(fact.kind == "code" for fact in facts):
            code_lines.extend(len(fact.text.splitlines()) for fact in facts)
        else:
            body = "\n".join(visible_body(fact) for fact in facts)
            prose.append((len(body.split()), len(body)))
    quality = {
        "slides": len(scenes), "layouts": len({scene["layout"] for scene in scenes}),
        "question_titles": sum(scene["title"].endswith("?") for scene in scenes),
        "question_transitions": sum(bool(scene.get("question")) for scene in scenes),
        "worked_examples": sum(scene.get("role") == "example" for scene in scenes),
        "procedure_slides": sum(scene.get("role") == "procedure" for scene in scenes),
        "recap_slides": sum(scene.get("role") == "recap" for scene in scenes),
        "max_prose_body_words": max((words for words, _ in prose), default=0),
        "prose_over_budget": sum(words > PROSE_WORDS_PER_SLIDE or chars > PROSE_CHARS_PER_SLIDE
                                 for words, chars in prose),
        "max_code_lines": max(code_lines, default=0),
        "code_over_budget": sum(lines > CODE_LINES_PER_SLIDE for lines in code_lines),
        "source_units": len(source), "source_in_notes_or_on_slide": len(source & (notes_ids | visible_ids)),
        "source_on_slide": len(source & visible_ids), "images": len(image_receipts), "images_embedded": len(embedded),
        "images_with_context": sum(receipt["caption_source"] is not None for receipt in embedded),
        "images_with_same_page_context": sum(
            receipt["caption_source"] is not None
            and source_position(receipt["image_id"])[0] == source_position(receipt["caption_source"])[0]
            for receipt in embedded
        ),
        "image_bounds_violations": sum(receipt["outside_image_region"] for receipt in embedded),
        "max_image_aspect_error": max((receipt["aspect_error"] for receipt in embedded), default=0),
        "fitted_overflow_boxes": sum(shape.name == "Continued in notes" for slide in deck.slides for shape in slide.shapes),
        "image_placements": image_receipts,
    }
    return output.getvalue(), quality


def export_powerpoint(result):
    deck = _new_deck(result)
    visuals = {visual["id"]: visual for visual in result.get("visuals") or []}
    for card in study_slides(result):
        title = card.get("title") or "Study slides"
        if card.get("kind") == "opening":
            slide = _slide(deck, title, "Think first", opening=True)
            setup = card.get("setup") or "Take a moment to consider your answer before continuing."
            _text(slide, setup, 0.75, 3.83, 11.3, 2.4, 24, MUTED)
            continue
        label = "Additional source material" if card.get("kind") == "appendix" else "Explore the answer"
        content = card.get("content") or []
        for index, (text, ids) in enumerate(_text_pages(content)):
            marker = f"Source · {', '.join(ids)}" if ids else ""
            visible_label = f"{label} · continued" if index else label
            slide = _slide(deck, title, visible_label, marker)
            _text(slide, text, 0.75, 2.12, 11.8, 4.65, 19)
        image_ids = dict.fromkeys(uid for item in content for uid in item.get("visual_ids", []))
        for uid in image_ids:
            if uid in visuals:
                slide = _slide(deck, title, "Source visual", f"Source · {uid}")
                _add_image(slide, visuals[uid])
    stream = BytesIO()
    deck.save(stream)
    return stream.getvalue()


def powerpoint_download(result, name):
    scenes, _ = compose(result, "rules", {})
    payload, _ = render_composition(result, scenes)
    return powerpoint_attachment(payload, name)


def powerpoint_attachment(payload, name):
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(name).stem).strip("-")[:90]
    filename = f"{stem or 'study-slides'}-deckly.pptx"
    return Response(payload,
                    media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
