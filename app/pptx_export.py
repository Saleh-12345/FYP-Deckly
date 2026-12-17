"""Render saved study cards as editable PowerPoint slides."""

import base64
import re
from collections import Counter
from math import ceil, sqrt
from io import BytesIO
from pathlib import Path

from fastapi.responses import Response
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE, MSO_CONNECTOR
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from app.presentation_layout import CANVAS, INK, LINE, MINT, MUTED, NAVY, ON_DARK, TEAL, WHITE, fits_text, fitted_text, rect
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


def _authored_title_height(title):
    return 1.10 if fits_text(title, 11.55, 1.10, 26, bold=True) else 1.75



def _lesson_frame(deck, scene):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.background.fill.solid()
    title = scene["title"]
    opening = scene["layout"] == "opening"
    argument = scene.get("role") == "argument"
    slide.background.fill.fore_color.rgb = RGBColor.from_string(
        NAVY if opening or argument else CANVAS if scene.get("role") == "reveal" else WHITE)
    title_height = _authored_title_height(title) if scene["layout"] == "authored" else 1.10
    title_top = 1.68 if opening else 1.02 if argument else .62
    fitted_text(slide, title, (.85, title_top, 11.55, 2.15 if opening else 1.55 if argument else title_height),
                44 if opening else 40 if argument else 33, minimum=26,
                bold=True, color=WHITE if opening or argument else INK,
                align=PP_ALIGN.CENTER if argument else None)
    if opening and scene.get("setup"):
        rect(slide, (.85, 3.94, .7, .03), MINT)
        fitted_text(slide, scene["setup"], (.85, 4.22, 10.5, 1.8), 24, minimum=19, color=ON_DARK)
    if question := scene.get("question"):
        fitted_text(slide, question, (.85, 1.80, 11.55, .61), 18, minimum=15, color=TEAL)
    fitted_text(slide, str(len(deck.slides)), (12.02, 6.92, .47, .28), 11,
                color=ON_DARK if opening or argument else MUTED)
    slide.notes_slide.notes_text_frame.text = title
    return slide


def _lesson_block(slide, fact, x, top, width, height, *, compact=False):
    if fact.label:
        fitted_text(slide, fact.label, (x, top, width, .32), 14, minimum=12, color=MUTED, bold=True)
        top += .35
        height -= .35
    code = fact.kind == "code"
    equation = fact.kind in {"equation", "model"}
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
    if takeaway := scene.get("takeaway"):
        fitted_text(slide, takeaway["text"], (.85, top, width, 1.02), 26, minimum=20, bold=True, color=TEAL)
        top += 1.16
        height -= 1.16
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
        wide = len(image_data) <= 3 and all(aspect >= 1.85 for _, _, _, aspect in image_data)
        beside = bool(facts) and (not wide or facts[0].kind == "model")
        if beside:
            image_x, image_y, image_w, image_h = 5.2, top, 7.2, height
        else:
            image_x, image_y, image_w = .85, top, width
            image_h = height * (.76 if wide and len(image_data) > 1 else .61) if facts else height
        columns = 1 if wide else min(ceil(sqrt(len(image_data))), 4)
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
            width = 4.04
        elif facts:
            top += image_h + .22
            height -= image_h + .22
    elif visuals and not facts:
        fitted_text(slide, "See the original slide for the diagram.", (.85, top, width, .62), 20, color=MUTED)
    if not facts:
        return receipts

    if scene.get("comparison") and len(facts) >= 2:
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
            if not image_data and fact.kind not in {"code", "model"}:
                row_height = min(row_height, .65 + .50 * weight)
            _lesson_block(slide, fact, .85, top, width, row_height, compact=compact)
            top += row_height + gap
    return receipts


def _worked_example(slide, example):
    fitted_text(slide, example["formula"], (.85, 2.47, 11.55, .60), 25, minimum=20, bold=True)
    fitted_text(slide, "Corner", (.85, 3.32, 2.3, .34), 16, color=MUTED)
    fitted_text(slide, "Objective value", (3.65, 3.32, 3.0, .34), 16, color=MUTED)
    rect(slide, (.85, 3.73, 5.75, .012), LINE)
    for index, (label, score) in enumerate(example["values"]):
        top = 3.83 + index * .42
        winner = label in example["winners"]
        color = TEAL if winner else INK
        fitted_text(slide, label, (.85, top, 2.3, .42), 20, minimum=17, color=color, bold=winner)
        fitted_text(slide, score, (3.65, top, 2.8, .42), 20, minimum=17, color=color, bold=winner)
    winners = ", ".join(example["winners"])
    headline = f"Highest among the listed corners · {winners}"
    fitted_text(slide, headline, (7.12, 3.88, 5.26, 1.7), 24, minimum=20, color=TEAL, bold=True)


def _argument_body(slide, blocks):
    if not blocks:
        return
    width = 11.55 / len(blocks)
    centers = [.85 + width * (index + .5) for index in range(len(blocks))]
    root_x = centers[len(centers) // 2] if len(centers) != 2 else sum(centers) / 2

    def connector(x1, y1, x2, y2):
        line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
        line.line.color.rgb = RGBColor.from_string(MINT)
        line.line.width = Pt(1)

    connector(root_x, 2.88, root_x, 3.38)
    if len(centers) > 1:
        connector(centers[0], 3.38, centers[-1], 3.38)
    for index, (center, block) in enumerate(zip(centers, blocks)):
        connector(center, 3.38, center, 3.67)
        x = .85 + index * width
        fitted_text(slide, block["text"], (x + .24, 4.00, width - .48, 1.5), 24,
                    minimum=19, bold=True, color=WHITE, align=PP_ALIGN.CENTER)


def _spatial_body(slide, scene, top, dark):
    form = scene.get("spatial")
    blocks = scene["authored_blocks"]
    if scene.get("images") or len(blocks) not in {2, 3}:
        return False
    if form not in {"flow", "timeline", "fork", "contrast"}:
        return False
    if (form == "fork" and len(blocks) != 3) or (form == "contrast" and len(blocks) != 2):
        return False
    accent, ink = (MINT, WHITE) if dark else (TEAL, INK)
    span = 11.55 / len(blocks)
    y = max(top + .37, 2.66)
    if form == "fork":
        boxes = [(4.1, y, 5.1), (.85, y + 2.05, 5.1), (7.4, y + 2.05, 5.1)]
    else:
        boxes = [(.85 + index * span, y + .55, span - .48) for index in range(len(blocks))]
    for block, (_, body_y, width) in zip(blocks, boxes):
        if body_y + 1.56 > 6.82 or not fits_text(block["text"], width, 1.05, 18) or not fits_text(block.get("label", ""), width, .42, 13, bold=True):
            return False

    def line(x1, y1, x2, y2):
        shape = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
        shape.line.color.rgb = RGBColor.from_string(accent)
        shape.line.width = Pt(1.5)

    if form == "timeline":
        line(.96, y + .10, .96 + span * (len(blocks) - 1), y + .10)
        for index in range(len(blocks)):
            dot = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.OVAL, Inches(.86 + index * span), Inches(y), Inches(.2), Inches(.2))
            dot.fill.solid()
            dot.fill.fore_color.rgb = RGBColor.from_string(accent)
            dot.line.fill.background()
    elif form == "flow":
        for index in range(1, len(blocks)):
            arrow = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.CHEVRON, Inches(.42 + index * span), Inches(y + 1.0),
                                           Inches(.32), Inches(.35))
            arrow.fill.solid()
            arrow.fill.fore_color.rgb = RGBColor.from_string(accent)
            arrow.line.fill.background()
    elif form == "fork":
        line(6.65, y + 1.55, 6.65, y + 1.75)
        line(3.40, y + 1.75, 9.95, y + 1.75)
        for x in (3.40, 9.95):
            line(x, y + 1.75, x, y + 1.95)
    else:
        line(6.50, y + .5, 6.50, y + 2.13)

    for block, (x, body_y, width) in zip(blocks, boxes):
        label = block.get("label")
        if label:
            fitted_text(slide, label, (x, body_y, width, .42), 17, minimum=13, color=accent, bold=True)
            body_y += .51
        fitted_text(slide, block["text"], (x, body_y, width, 1.05), 27, minimum=18, color=ink, bold=True)
    return True


def _story_map(slide, graph, top, dark, *, parent):
    """Draw a top-down editable claim map: parent claim below it, supporting parts beneath."""
    if not graph:
        return None
    center = 13.333 / 2
    parts = [part for part in graph.get("parts", []) if part][:3]
    consequence = graph.get("return", "")
    if not parts and not consequence:
        return None
    accent = MINT if dark else TEAL
    paper = NAVY if dark else CANVAS
    border = TEAL if dark else LINE
    ink = WHITE if dark else INK
    current_ink = INK if dark else WHITE

    # Sized to stay legible when the slide is projected or recorded, not only on a laptop screen.
    parent_box = (2.866, top + .02, 7.60, .52) if parent else None
    current_box = (2.366, top + (.82 if parent else .02), 8.60, .64)
    claim = graph.get("claim", "")
    if not fits_text(claim, current_box[2] - .28, .56, 13, bold=True):
        return None
    if parent_box and not fits_text(graph.get("parent", ""), parent_box[2] - .28, .44, 11):
        return None
    if parent_box and not fits_text(graph.get("link", "").upper(), 2.0, .28, 10, bold=True):
        return None
    if parts:
        n = len(parts)
        gap = .25
        if n == 1:
            parts_w, x0 = 5.0, center - 2.5
        elif n == 2:
            parts_w, x0 = 5.0, center - 5.125
        else:
            parts_w, x0 = (11.55 - 2 * gap) / 3, .85
        parts_y = top + (1.62 if parent else .82)
        if any(not fits_text(part, parts_w - .24, .70, 11) for part in parts):
            return None
    elif not fits_text(consequence, 8.32, .52, 11):
        return None

    def line(x1, y1, x2, y2):
        connector = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
        connector.line.color.rgb = RGBColor.from_string(accent)
        connector.line.width = Pt(1.25)

    def down_arrow(y):
        arrow = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.DOWN_ARROW, Inches(center - .08), Inches(y),
                                       Inches(.16), Inches(.14))
        arrow.fill.solid()
        arrow.fill.fore_color.rgb = RGBColor.from_string(accent)
        arrow.line.fill.background()
        arrow.name = "Claim map link"

    def node(box, fill, stroke, text, size, minimum, color, *, bold=False, inset=.14, name=""):
        shape = rect(slide, box, fill, stroke, rounded=False)
        if name:
            shape.name = name
        label = fitted_text(slide, text, (box[0] + inset, box[1] + .04, box[2] - inset * 2, box[3] - .08),
                            size, minimum=minimum, color=color, bold=bold)
        label.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE

    if parent_box:
        node(parent_box, paper, border, graph["parent"], 14, 11, ink, inset=.14, name="Claim map parent")
        down_arrow(top + .59)
        fitted_text(slide, graph["link"].upper(), (center - 2.25, top + .54, 2.0, .28), 12, minimum=10,
                    color=accent, bold=True, align=PP_ALIGN.RIGHT)
    node(current_box, accent, None, claim, 17, 13, current_ink, bold=True, inset=.14, name="Claim map claim")
    current_bottom = current_box[1] + current_box[3]
    if parts:
        rail = current_bottom + .14
        line(center, current_bottom, center, rail)
        centers = [x0 + index * (parts_w + gap) + parts_w / 2 for index in range(n)]
        line(centers[0], rail, centers[-1], rail)
        for index, (part_center, part) in enumerate(zip(centers, parts)):
            line(part_center, rail, part_center, parts_y)
            box = (x0 + index * (parts_w + gap), parts_y, parts_w, .78)
            node(box, paper, border, part, 14, 11, ink, inset=.12, name="Claim map part")
        bottom = parts_y + .78
    else:
        consequence_y = current_bottom + .24
        down_arrow(current_bottom + .05)
        node((2.366, consequence_y, 8.60, .60), paper, border, consequence, 14, 11, ink,
             inset=.14, name="Claim map consequence")
        bottom = consequence_y + .60
    return bottom + .26


def _authored_body(slide, scene):
    """Render the author's short visible evidence without pulling in speaker notes."""
    role = scene["role"]
    dark = role == "challenge"
    blocks = scene["authored_blocks"]
    if role == "argument":
        _argument_body(slide, blocks)
        return []
    top = _authored_title_height(scene["title"]) + .90
    if scene.get("hypothetical"):
        fitted_text(slide, "Hypothetical scenario", (.85, top - .23, 11.55, .35), 15,
                    color=MINT if dark else TEAL)
        top += .26
    graph = scene.get("bridge") or scene.get("overview")
    graph_top = _story_map(slide, graph, top - .08, dark, parent=bool(scene.get("bridge"))) if graph else None
    if graph_top is not None:
        top = graph_top
    elif _spatial_body(slide, scene, top, dark):
        slide.name = "Relationship diagram"
        return []
    images = []
    receipts = []
    for visual in scene.get("images", []):
        uid = visual["id"]
        try:
            stream, aspect = _image_data(visual)
        except (IndexError, KeyError, OSError, ValueError, Image.DecompressionBombError):
            receipts.append({"image_id": uid, "embedded": False})
        else:
            images.append((uid, stream, aspect, visual.get("slide") or source_position(uid)[0]))

    labels = [block.get("label") or "" for block in blocks]
    if role == "process":
        labels = [f"{index}. {label}" if label else f"Step {index}" for index, label in enumerate(labels, 1)]

    def label_space(label, width):
        if not label:
            return 0
        height = .36
        while not fits_text(label, width, height, 13, bold=True):
            height += .25
        return height + .06

    bold_body = role == "reveal"
    bullet_indent = .30

    def needed_height(block, label, width, size):
        line_height = size * 1.25 / 72 + .06
        body_height = line_height
        text_width = max(1.0, width - bullet_indent)
        while not fits_text(block["text"], text_width, body_height, size, bold=bold_body) and body_height < 3.05:
            body_height += .04
        return label_space(label, width) + body_height + .03

    def try_layout(width, height, horizontal, size, center):
        if horizontal:
            gap = .55
            span = (width - gap * (len(blocks) - 1)) / len(blocks)
            heights = [needed_height(block, label, span, size) for block, label in zip(blocks, labels)]
            row = max(heights)
            if row > height:
                return None
            y = top + max(0, (height - row) / 2) if center else top
            return [(.85 + index * (span + gap), y, span, row) for index in range(len(blocks))]
        heights = [needed_height(block, label, width, size) for block, label in zip(blocks, labels)]
        gap = .30 if not images else .24
        total = sum(heights) + gap * (len(blocks) - 1)
        if total > height:
            return None
        y = top + max(0, (height - total) / 2) if center else top
        boxes = []
        for block_height in heights:
            boxes.append((.85, y, width, block_height))
            y += block_height + gap
        return boxes

    def layout(width, height, horizontal, *, center, with_images):
        # Start large so two short points fill a projected slide; the loop shrinks only when needed.
        target = 28 if dark else 26
        if graph_top is not None:
            target = min(target, 22)
        if horizontal:
            target = min(target, 26)
        if with_images:
            target = min(target, 20)
        floor = min(target, 15 if with_images or graph_top is not None else 16)
        for size in range(target, floor - 1, -1):
            boxes = try_layout(width, height, horizontal, size, center)
            if boxes:
                return boxes, size
        return None

    horizontal = 2 <= len(blocks) <= 3 and (not images or role in {"compare", "process"})
    width, height = 11.55, 6.70 - top
    boxes, body_size = layout(width, height, horizontal, center=False, with_images=False)
    if images:
        if horizontal:
            image_box = (.85, 4.52, width, 2.12)
            candidate = layout(width, 4.30 - top, horizontal, center=False, with_images=True)
            fits_above_images = bool(candidate) and all(y + h <= 4.31 for _, y, _, h in candidate[0])
        else:
            image_box = (7.72, top, 4.68, height)
            candidate = layout(6.55, height, horizontal, center=False, with_images=True)
            fits_above_images = True
        if candidate and fits_above_images:
            boxes, body_size = candidate
            image_x, image_y, image_width, image_height = image_box
            for index, (uid, stream, aspect, page) in enumerate(images):
                cell_width = image_width / len(images) if horizontal else image_width
                cell_height = image_height if horizontal else image_height / len(images)
                x = image_x + index * cell_width if horizontal else image_x
                y = image_y if horizontal else image_y + index * cell_height
                receipt = _picture(slide, stream, aspect, (x + .05, y + .05, cell_width - .1, cell_height - .1), uid)
                refs = scene["evidence_refs"]
                context = next((ref for ref in refs if page is not None and source_position(ref)[0] == page and ref != uid), None)
                receipts.append({**receipt, "embedded": True, "caption_source": context,
                                 "same_page_context": context is not None})
        else:
            receipts.extend({"image_id": uid, "embedded": False} for uid, *_ in images)
    if not boxes:
        boxes, body_size = layout(width, height, False, center=False, with_images=False) or ([(.85, top, width, height / max(1, len(blocks)))], 15)
    accent = MINT if dark else TEAL
    if horizontal and len(boxes) > 1:
        row_top = min(box[1] for box in boxes)
        row_bottom = max(box[1] + box[3] for box in boxes)
        for left, right in zip(boxes, boxes[1:]):
            x = (left[0] + left[2] + right[0]) / 2
            divider = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x), Inches(row_top + .04),
                                                 Inches(x), Inches(row_bottom - .04))
            divider.line.color.rgb = RGBColor.from_string(TEAL if dark else LINE)
            divider.line.width = Pt(1)
            divider.name = "Subtopic divider"
    for index, (block, label, (x, y, w, h)) in enumerate(zip(blocks, labels, boxes)):
        if label:
            space = label_space(label, w)
            fitted_text(slide, label, (x, y, w, space - .06), 17, minimum=13, bold=True, color=accent)
            y, h = y + space, h - space
        marker = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.OVAL, Inches(x + .01),
                                        Inches(y + body_size * 1.25 / 72 * .36),
                                        Inches(.09), Inches(.09))
        marker.fill.solid()
        marker.fill.fore_color.rgb = RGBColor.from_string(accent)
        marker.line.fill.background()
        marker.shadow.inherit = False
        marker.name = "Subtopic bullet"
        fitted_text(slide, block["text"], (x + .28, y, w - .28, h), body_size, minimum=max(13, min(body_size, 15)),
                    bold=bold_body and index == 0, color=WHITE if dark else INK)
    return receipts


def _local_challenge_body(slide, scene):
    if scene.get("setup"):
        fitted_text(slide, scene["setup"], (.85, 2.0, 10.8, 1.2), 28, minimum=22, color=WHITE)
    for index, choice in enumerate(scene.get("choices", [])):
        fitted_text(slide, choice, (.85 + index * 3.9, 4.00, 3.55, 1.22), 25, minimum=19, color=MINT)


def _phrases(text, length=8):
    words = re.findall(r"[\w'-]+", text.casefold())
    return set(zip(*(words[offset:] for offset in range(length))))


def render_composition(result, scenes):
    deck = _new_deck(result)
    notes_ids, visible_ids, image_receipts = set(), set(), []
    for scene in scenes:
        slide = _lesson_frame(deck, scene)
        if scene["layout"] == "authored":
            receipts = _authored_body(slide, scene)
            image_receipts.extend(receipts)
            visible_ids.update(item["image_id"] for item in receipts if item["embedded"])
            page_numbers = list(dict.fromkeys(page for uid in scene["evidence_refs"]
                                               if (page := source_position(uid)[0]) is not None))
            if page_numbers:
                fitted_text(slide, "Source slides · " + ", ".join(map(str, page_numbers[:8])),
                            (.85, 7.03, 10.7, .25), 10,
                            color=ON_DARK if scene["role"] == "argument" else MUTED)
            if scene["evidence_refs"]:
                slide.notes_slide.notes_text_frame.text += "\n\nCited source IDs: " + ", ".join(scene["evidence_refs"])
        elif scene["layout"] == "challenge":
            _local_challenge_body(slide, scene)
        elif scene["layout"] == "lesson":
            example = scene.get("worked_example")
            if example:
                _worked_example(slide, example)
                visible_ids.update(example["sources"])
            receipts = [] if example else _lesson_body(slide, scene)
            image_receipts.extend(receipts)
            visible_ids.update(receipt["image_id"] for receipt in receipts if receipt["embedded"])
            visible_ids.update(uid for fact in scene["facts"] for uid in fact.sources)
            visible_ids.update(scene.get("takeaway", {}).get("sources", []))
            title_ids = [uid for uid, text in scene.get("notes", {}).items() if text.strip() == scene["title"]]
            visible_ids.update(title_ids)
            refs = list(dict.fromkeys([*title_ids, *(uid for fact in scene["facts"] for uid in fact.sources),
                                       *((example or {}).get("sources", [])),
                                       *scene.get("takeaway", {}).get("sources", [])]))
            if refs:
                fitted_text(slide, "Source · " + ", ".join(refs[:4]), (.85, 7.03, 10.7, .25), 10, color=MUTED)
        if notes := scene.get("notes"):
            notes_ids.update(notes)
            notes_frame = slide.notes_slide.notes_text_frame
            notes_frame.text += "\n\nOriginal source\n" + "\n\n".join(f"[{uid}]\n{text}" for uid, text in notes.items())
        if scene.get("presenter_notes"):
            slide.notes_slide.notes_text_frame.text += "\n\n" + scene["presenter_notes"]
        if scene.get("review_notes"):
            slide.notes_slide.notes_text_frame.text += "\n\nReview notes\n" + "\n".join(scene["review_notes"])
        if scene.get("original_question") and scene["original_question"] != scene["title"]:
            slide.notes_slide.notes_text_frame.text += "\n\nQuestion in the source plan\n" + scene["original_question"]
    output = BytesIO()
    deck.save(output)
    source = set(result.get("ids") or notes_ids)
    embedded = [receipt for receipt in image_receipts if receipt["embedded"]]
    prose = []
    authored_prose = []
    authored_visible_words = []
    copied_blocks = authored_blocks_count = 0
    source_text = {uid: text for scene in scenes for uid, text in scene.get("notes", {}).items()}
    roles = Counter(scene.get("role") for scene in scenes)
    code_lines = []
    for scene in scenes:
        if scene["layout"] == "authored":
            body = " ".join(block["text"] for block in scene["authored_blocks"])
            labels = sum(len(block.get("label", "").split()) for block in scene["authored_blocks"])
            body_words = len(body.split()) + labels
            authored_prose.append((body_words, len(body)))
            authored_visible_words.append(body_words + len(scene["title"].split()))
            source_phrases = set().union(*(_phrases(source_text.get(uid, "")) for uid in scene["evidence_refs"]))
            authored_blocks_count += len(scene["authored_blocks"])
            copied_blocks += sum(bool(_phrases(block["text"]) & source_phrases) for block in scene["authored_blocks"])
            normalized = re.sub(r"\s+", " ", body).casefold()
            for uid in scene["evidence_refs"]:
                text = source_text.get(uid, "").strip()
                if len(text.split()) >= 3 and re.sub(r"\s+", " ", text).casefold() in normalized:
                    visible_ids.add(uid)
            continue
        if scene["layout"] != "lesson":
            continue
        facts = [fact for fact in scene["facts"] if fact.text != scene["title"]]
        if any(fact.kind == "code" for fact in facts):
            code_lines.extend(len(fact.text.splitlines()) for fact in facts)
        else:
            body = "\n".join(visible_body(fact) for fact in facts if fact.kind != "model")
            prose.append((len(body.split()), len(body)))
    quality = {
        "slides": len(scenes), "layouts": len({(scene["layout"], scene["role"] if scene["layout"] == "authored" else None)
                                               for scene in scenes}),
        "question_titles": sum(scene["title"].endswith("?") for scene in scenes),
        "question_transitions": sum(bool(scene.get("question")) for scene in scenes),
        "worked_examples": roles["example"],
        "procedure_slides": sum(scene.get("role") == "procedure" for scene in scenes),
        "recap_slides": sum(scene.get("role") == "recap" for scene in scenes),
        "authored_slides": sum(scene["layout"] == "authored" for scene in scenes),
        "challenge_slides": roles["challenge"],
        "reveal_slides": roles["reveal"],
        "comparison_slides": roles["compare"] + sum(bool(scene.get("comparison")) for scene in scenes),
        "process_slides": roles["process"],
        "authored_blocks": authored_blocks_count,
        "authored_blocks_with_verbatim_source": copied_blocks,
        "authored_max_body_words": max((words for words, _ in authored_prose), default=0),
        "authored_max_visible_words": max(authored_visible_words, default=0),
        "authored_typical_visible_words": round(sum(authored_visible_words) / len(authored_visible_words), 1)
        if authored_visible_words else 0,
        "pyramid_maps": roles["argument"],
        "relationship_diagrams": sum(slide.name == "Relationship diagram" for slide in deck.slides),
        "embedded_bridges": sum(bool(scene.get("bridge")) for scene in scenes),
        "overview_maps": sum(bool(scene.get("overview")) for scene in scenes),
        "slides_linked_to_pillars": sum(bool(scene.get("pillar")) for scene in scenes),
        "authored_source_units_cited": len(source & {uid for scene in scenes for uid in scene.get("evidence_refs", [])}),
        "teaching_brief_slides": sum(bool(scene.get("teaching_mode")) for scene in scenes),
        "max_prose_body_words": max((words for words, _ in prose), default=0),
        "prose_over_budget": sum(words > PROSE_WORDS_PER_SLIDE or chars > PROSE_CHARS_PER_SLIDE
                                 for words, chars in prose),
        "max_code_lines": max(code_lines, default=0),
        "code_over_budget": sum(lines > CODE_LINES_PER_SLIDE for lines in code_lines),
        "source_units": len(source), "source_in_notes_or_on_slide": len(source & (notes_ids | visible_ids)),
        "source_on_slide": len(source & visible_ids), "images": len(image_receipts), "images_embedded": len(embedded),
        "source_images": len(result.get("visuals") or []),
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
    scenes = result.get("authored_scenes") or compose(result, "rules", {})[0]
    payload, _ = render_composition(result, scenes)
    return powerpoint_attachment(payload, name)


def powerpoint_attachment(payload, name):
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(name).stem).strip("-")[:90]
    filename = f"{stem or 'study-slides'}-deckly.pptx"
    return Response(payload,
                    media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
