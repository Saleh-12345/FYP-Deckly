"""Read a .pptx into units with stable IDs like S4.2 (slide 4, unit 2)."""
import base64
import re
from functools import lru_cache

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

MATH = re.compile(r"[=∑∫√≤≥≠±×÷∂∇]")


def _flatten(shapes):
    for s in shapes:
        try:
            is_group = s.shape_type == MSO_SHAPE_TYPE.GROUP
        except NotImplementedError:
            is_group = False
        if is_group:
            yield from _flatten(s.shapes)
        else:
            yield s


@lru_cache(maxsize=1)
def _ocr_engine():
    from rapidocr import RapidOCR
    return RapidOCR()


def extract(path, with_visuals=False, slide_range=None):
    """Extract text and OCR from a deck; optionally return original embedded images."""
    units, terms, visuals = [], [], []
    ocr = None
    ocr_error = None
    slides = Presentation(str(path)).slides
    first, last = slide_range or (1, len(slides))
    if slide_range and not 1 <= first <= last <= len(slides):
        raise ValueError(f"Slide range must be within 1–{len(slides)}.")
    for n in range(first, last + 1):
        slide = slides[n - 1]
        title_shape = slide.shapes.title
        title = title_shape.text.strip() if title_shape is not None else ""
        start = len(units)
        k = 0
        for shape in _flatten(slide.shapes):
            lines = []
            is_picture = shape.shape_type == MSO_SHAPE_TYPE.PICTURE
            if is_picture:
                image = shape.image
                try:
                    if ocr is None and ocr_error is None:
                        try:
                            ocr = _ocr_engine()
                        except ImportError:
                            ocr_error = "RapidOCR is not installed. Install dependencies from requirements.txt."
                    if ocr is not None:
                        result = ocr(image.blob)
                        lines.extend(text.strip() for text in (result.txts or ()) if text.strip())
                except Exception:
                    # A failed OCR attempt must not cause the original image to be dropped.
                    ocr_error = ocr_error or "OCR failed on one or more images; the original visuals are still preserved."

                k += 1
                uid = f"S{n}.{k}"
                ocr_text = "\n".join(lines)
                text = ocr_text or f"[Image or diagram on slide {n}; visual preserved.]"
                units.append({"id": uid, "slide": n, "text": "[Text recognized in image]\n" + text})
                mime = image.content_type or "application/octet-stream"
                visuals.append({
                    "id": uid,
                    "slide": n,
                    "data_url": f"data:{mime};base64,{base64.b64encode(image.blob).decode('ascii')}",
                    "ocr_text": ocr_text,
                })
            elif shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs).strip()
                    if not text:
                        continue
                    lines.append(text)
                    for r in para.runs:  # a bold run inside a longer line = a defined term
                        t = r.text.strip()
                        if r.font.bold and 2 <= len(t) <= 60 and t != text:
                            terms.append(t)
            elif getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        lines.append(" | ".join(cells))
            if lines:
                k += 1
                units.append({"id": f"S{n}.{k}", "slide": n, "text": "\n".join(lines)})
        if k == 0:  # never drop a slide silently
            units.append({"id": f"S{n}.1", "slide": n, "text": "[No readable text on this slide: image or diagram only.]"})
        for unit in units[start:]:
            unit["title"] = title
    result = (units, list(dict.fromkeys(terms)))
    if with_visuals:
        return (*result, visuals, ocr_error)
    return result


def formulas(units):
    """Short lines that look like formulas."""
    found = []
    for u in units:
        for line in u["text"].split("\n"):
            if MATH.search(line) and len(line) <= 120 and len(line.split()) <= 12:
                found.append(line.strip())
    return list(dict.fromkeys(found))


def units_text(units):
    return "\n\n".join(f"[{u['id']}] {u['text']}" for u in units)
