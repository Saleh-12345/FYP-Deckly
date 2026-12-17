"""Render saved study cards as editable PowerPoint slides."""

import base64
import re
from math import ceil, sqrt
from io import BytesIO
from pathlib import Path

from fastapi.responses import Response
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches

from app.presentation_layout import INK, MUTED, TEAL, WHITE, fitted_text
from app.slide_composition import (CODE_LINES_PER_SLIDE, PROSE_CHARS_PER_SLIDE,
                                   PROSE_WORDS_PER_SLIDE, compose, source_position, visible_body)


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


def _image_data(visual):
    blob = base64.b64decode(visual["data_url"].split(",", 1)[1], validate=True)
    with Image.open(BytesIO(blob)) as image:
        width, height = image.size
        if image.format in {"PNG", "JPEG"}:
            return BytesIO(blob), width / height
        stream = BytesIO()
        image.convert("RGBA").save(stream, format="PNG")
        stream.seek(0)
        return stream, width / height


def _lesson_frame(deck, scene):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(WHITE)
    title = scene["title"]
    opening = scene["layout"] == "opening"
    fitted_text(slide, title, (.85, 2.0 if opening else .62, 11.55, 2.2 if opening else 1.10),
                42 if opening else 32, minimum=26, bold=True)
    if opening and scene.get("setup"):
        fitted_text(slide, scene["setup"], (.85, 4.30, 11.55, 1.55), 23, minimum=18, color=MUTED)
    if question := scene.get("question"):
        fitted_text(slide, question, (.85, 1.80, 11.55, .61), 18, minimum=15, color=TEAL)
    fitted_text(slide, str(len(deck.slides)), (12.03, 7.03, .45, .25), 11, color=MUTED)
    slide.notes_slide.notes_text_frame.text = title
    return slide


def _lesson_block(slide, fact, x, top, width, height, *, compact=False):
    if fact.label:
        fitted_text(slide, fact.label, (x, top, width, .32), 14, minimum=12, color=MUTED, bold=True)
        top += .35
        height -= .35
    code = fact.kind == "code"
    equation = fact.kind == "equation"
    size = 24 if not compact else 20
    fitted_text(slide, fact.text, (x, top, width, height), size, minimum=15 if compact or code else 19,
                color=TEAL if equation else INK, bold=equation,
                font_name="Liberation Mono" if code else "Arial")


def _lesson_body(slide, scene):
    facts = scene["facts"]
    visuals = scene.get("images", [])
    top = 2.52 if scene.get("question") else 1.94
    height = 6.78 - top
    width = 11.55
    receipts = []
    title_context = [uid for uid, text in scene.get("notes", {}).items() if text.strip(" .") == scene["title"]]
    image_data = []
    for visual in visuals:
        uid = visual["id"]
        try:
            stream, aspect = _image_data(visual)
        except (IndexError, KeyError, OSError, ValueError, Image.DecompressionBombError):
            receipts.append({"image_id": uid, "embedded": False})
        else:
            image_data.append((uid, visual.get("slide") or source_position(uid)[0], stream, aspect))

    if image_data:
        beside = bool(facts) and (len(image_data) > 1 or image_data[0][3] < 1.85)
        if beside:
            image_x, image_y, image_w, image_h = 5.66, top, 6.74, height
        else:
            image_x, image_y, image_w = .85, top, width
            image_h = height * .61 if facts else height
        columns = min(ceil(sqrt(len(image_data))), 4)
        rows = ceil(len(image_data) / columns)
        cell_w, cell_h = image_w / columns, image_h / rows
        for index, (uid, page, stream, aspect) in enumerate(image_data):
            x = image_x + index % columns * cell_w
            y = image_y + index // columns * cell_h
            receipt = _picture(slide, stream, aspect, (x + .04, y + .04, cell_w - .08, cell_h - .08), uid)
            references = [*(fact.source for fact in facts), *title_context]
            context = next((uid for uid in references if page is not None and source_position(uid)[0] == page), None)
            receipts.append({**receipt, "embedded": True, "caption_source": context,
                             "evidence_sources": [fact.source for fact in facts], "same_page_context": context is not None,
                             "placement": "beside" if beside else "above" if facts else "full"})
        if beside:
            width = 4.43
        elif facts:
            top += image_h + .22
            height -= image_h + .22
    elif visuals and not facts:
        fitted_text(slide, "See the original slide for the diagram.", (.85, top, width, .62), 20, color=MUTED)
    if not facts:
        return receipts

    if scene.get("comparison"):
        for index, fact in enumerate(facts[:2]):
            _lesson_block(slide, fact, .85 + index * 5.91, top, 5.48, height * .52)
        supporting = facts[2:]
        support_height = height * .40
        for index, fact in enumerate(supporting):
            row_height = support_height / len(supporting)
            _lesson_block(slide, fact, .85, top + height * .60 + index * row_height, width, row_height)
    else:
        weights = [max(1, len(fact.text.split()) / (12 if image_data else 19)) + (.35 if fact.label else 0)
                   for fact in facts]
        gap = .12
        available = height - gap * (len(facts) - 1)
        compact = bool(image_data)
        for fact, weight in zip(facts, weights):
            row_height = available * weight / sum(weights)
            _lesson_block(slide, fact, .85, top, width, row_height, compact=compact)
            top += row_height + gap
    return receipts


def render_composition(result, scenes):
    deck = _new_deck(result)
    notes_ids, visible_ids, image_receipts = set(), set(), []
    for scene in scenes:
        slide = _lesson_frame(deck, scene)
        if scene["layout"] == "lesson":
            receipts = _lesson_body(slide, scene)
            image_receipts.extend(receipts)
            visible_ids.update(receipt["image_id"] for receipt in receipts if receipt["embedded"])
            visible_ids.update(uid for fact in scene["facts"] for uid in fact.sources)
            title_ids = [uid for uid, text in scene.get("notes", {}).items() if text.strip() == scene["title"]]
            visible_ids.update(title_ids)
            refs = list(dict.fromkeys([*title_ids, *(uid for fact in scene["facts"] for uid in fact.sources)]))
            if refs:
                fitted_text(slide, "Source · " + ", ".join(refs[:4]), (.85, 7.03, 10.7, .25), 10, color=MUTED)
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
        "teaching_brief_slides": sum(bool(scene.get("teaching_mode")) for scene in scenes),
        "max_prose_body_words": max((words for words, _ in prose), default=0),
        "prose_over_budget": sum(words > PROSE_WORDS_PER_SLIDE or chars > PROSE_CHARS_PER_SLIDE
                                 for words, chars in prose),
        "max_code_lines": max(code_lines, default=0),
        "code_over_budget": sum(lines > CODE_LINES_PER_SLIDE for lines in code_lines),
        "source_units": len(source), "source_in_notes_or_on_slide": len(source & (notes_ids | visible_ids)),
        "source_on_slide": len(source & visible_ids), "images": len(image_receipts), "images_embedded": len(embedded),
        "images_with_context": sum(receipt["caption_source"] is not None for receipt in embedded),
        "images_with_same_page_context": sum(receipt["same_page_context"] for receipt in embedded),
        "image_bounds_violations": sum(receipt["outside_image_region"] for receipt in embedded),
        "max_image_aspect_error": max((receipt["aspect_error"] for receipt in embedded), default=0),
        "fitted_overflow_boxes": sum(shape.name == "Continued in notes" for slide in deck.slides for shape in slide.shapes),
        "image_placements": image_receipts,
    }
    return output.getvalue(), quality


def export_powerpoint(result):
    scenes, _ = compose(result, "linear", {})
    payload, _ = render_composition(result, scenes)
    return payload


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
