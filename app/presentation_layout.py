"""Editable widescreen slide furniture and conservative text fitting."""

import re
from functools import lru_cache

from PIL import ImageFont
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.util import Inches, Pt


NAVY = "101C31"
INK = "192842"
MUTED = "53647B"
LINE = "D8E2EC"
CANVAS = "F4F7FB"
WHITE = "FFFFFF"
TEAL = "086F70"
TEAL_LIGHT = "DCF4EF"
MINT = "72DFCE"
ON_DARK = "BBD2E2"
FONT = "Arial"


@lru_cache(maxsize=128)
def _font(size, bold, font_name):
    family = "LiberationMono" if font_name == "Liberation Mono" else "LiberationSans"
    name = f"{family}-{'Bold' if bold else 'Regular'}.ttf"
    try:
        return ImageFont.truetype(name, size * 4)
    except OSError:
        return ImageFont.load_default(size=size * 4)


def _wrap(text, font, width, *, preserve_spaces=False):
    lines = []
    for paragraph in text.split("\n"):
        if preserve_spaces and font.getlength(paragraph) <= width:
            lines.append(paragraph)
            continue
        line = ""
        for word in paragraph.split():
            trial = f"{line} {word}" if line else word
            if font.getlength(trial) <= width:
                line = trial
                continue
            if line:
                lines.append(line)
            line = ""
            for character in word:
                if line and font.getlength(line + character) > width:
                    lines.append(line)
                    line = ""
                line += character
        lines.append(line)
    return lines


def fits_text(text, width, height, size, *, bold=False):
    lines = _wrap(str(text), _font(size, bold, FONT), width * 72 * 4 * .96)
    return len(lines) <= max(1, int((height * 72 - 2) / (size * 1.25)))


def fitted_text(slide, text, box, size, *, minimum=None, color=INK, bold=False, align=None, font_name=FONT):
    """Fit measured lines in a fixed box and mark the rare visible truncation."""
    left, top, width, height = box
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text or ""))
    floor = minimum if minimum is not None else size
    limit = width * 72 * 4 * .96
    for point in range(size, floor - 1, -1):
        font = _font(point, bold, font_name)
        lines = _wrap(text, font, limit, preserve_spaces=font_name != FONT)
        spacing = point * 1.25
        capacity = max(1, int((height * 72 - 2) / spacing))
        if len(lines) <= capacity:
            break
    trimmed = len(lines) > capacity
    if trimmed:
        lines = lines[:capacity]
        while lines[-1] and font.getlength(lines[-1] + "…") > limit:
            lines[-1] = lines[-1][:-1]
        lines[-1] = lines[-1].rstrip() + "…"
    shape = slide.shapes.add_textbox(*(Inches(value) for value in box))
    if trimmed:
        shape.name = "Continued in notes"
    frame = shape.text_frame
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.word_wrap = False
    frame.text = "\n".join(lines)
    for paragraph in frame.paragraphs:
        paragraph.font.name = font_name
        paragraph.font.size = Pt(point)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = RGBColor.from_string(color)
        paragraph.space_after = Pt(0)
        paragraph.space_before = Pt(0)
        paragraph.line_spacing = Pt(spacing)
        if align is not None:
            paragraph.alignment = align
    return shape


def rect(slide, box, fill, stroke=None, *, rounded=False):
    geometry = MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE if rounded else MSO_AUTO_SHAPE_TYPE.RECTANGLE
    shape = slide.shapes.add_shape(geometry, *(Inches(value) for value in box))
    shape.shadow.inherit = False
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(fill)
    if stroke:
        shape.line.color.rgb = RGBColor.from_string(stroke)
        shape.line.width = Pt(.8)
    else:
        shape.line.fill.background()
    if rounded:
        shape.adjustments[0] = .09
    return shape


def frame(deck, title, section, source="", *, dark=False, has_prompt=False):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(NAVY if dark else CANVAS)
    fitted_text(slide, section, (.76, .42, 11.8, .30), 12, color=MINT if dark else TEAL, bold=True)
    if dark:
        fitted_text(slide, title, (.76, 1.38, 11.8, 3.05), 51, minimum=36, color=WHITE, bold=True)
        rect(slide, (.76, 4.74, 1.55, .055), MINT)
    else:
        fitted_text(slide, title, (.76, .94, 11.85, .96 if has_prompt else 1.18), 33, minimum=24, bold=True)
    rect(slide, (.76, 6.90, 11.81, .011), "39536B" if dark else LINE)
    fitted_text(slide, source, (.76, 7.04, 10.8, .27), 10, color=ON_DARK if dark else MUTED)
    fitted_text(slide, f"{len(deck.slides):02}", (12.10, 7.00, .46, .30), 12,
                color=ON_DARK if dark else TEAL, bold=True)
    slide.notes_slide.notes_text_frame.text = title
    return slide
