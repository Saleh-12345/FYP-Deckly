"""Read a .pptx into units with stable IDs like S4.2 (slide 4, unit 2)."""
import base64
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app.pipeline.slide_visuals import browser_visuals, compatibility_visuals

MATH = re.compile(r"[=∑∫√≤≥≠±×÷∂∇]")
SUPPORTED_EXTENSIONS = frozenset({".ppt", ".pptx", ".pdf", ".docx"})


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


def _extract_pptx(path, with_visuals=False, slide_range=None):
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
        if with_visuals:
            visuals.extend(compatibility_visuals(slide, n))
        for unit in units[start:]:
            unit["title"] = title
    result = (units, list(dict.fromkeys(terms)))
    if with_visuals:
        return (*result, browser_visuals(visuals), ocr_error)
    return result


def _extract_pdf(path, with_visuals=False, slide_range=None):
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are not supported.")
    page_count = len(reader.pages)
    if not page_count:
        raise ValueError("The PDF contains no pages.")
    first, last = slide_range or (1, page_count)
    if slide_range and not 1 <= first <= last <= page_count:
        raise ValueError(f"Page range must be within 1–{page_count}.")

    title = str(getattr(reader.metadata, "title", "") or "").strip()
    units = []
    empty_pages = []
    for number in range(first, last + 1):
        text = (reader.pages[number - 1].extract_text() or "").strip()
        if not text:
            empty_pages.append(number)
            text = f"[No extractable text on PDF page {number}; scanned images are not OCR-processed.]"
        units.append({"id": f"S{number}.1", "slide": number, "title": title or f"Page {number}", "text": text})

    warning = ("Some PDF pages have no extractable text; scanned images are not OCR-processed."
               if empty_pages else None)
    result = (units, [])
    if with_visuals:
        return (*result, [], warning)
    return result


def _extract_docx(path, with_visuals=False):
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(str(path))
    title = (document.core_properties.title or "").strip() or Path(path).stem
    units, terms = [], []
    for block in document.element.body.iterchildren():
        if isinstance(block, CT_P):
            paragraph = Paragraph(block, document)
            text = paragraph.text.strip()
            if not text:
                continue
            units.append({"id": f"S1.{len(units) + 1}", "slide": 1, "title": title, "text": text})
            for run in paragraph.runs:
                term = run.text.strip()
                if run.bold and 2 <= len(term) <= 60 and term != text:
                    terms.append(term)
        elif isinstance(block, CT_Tbl):
            table = Table(block, document)
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    text = " | ".join(cells)
                    units.append({"id": f"S1.{len(units) + 1}", "slide": 1, "title": title, "text": text})

    if not units:
        units.append({"id": "S1.1", "slide": 1, "title": title, "text": "[No readable text in this document.]"})
    has_images = any("image" in relation.reltype for relation in document.part.rels.values())
    warning = "Embedded DOCX images are not extracted; only document text and tables are processed." if has_images else None
    result = (units, list(dict.fromkeys(terms)))
    if with_visuals:
        return (*result, [], warning)
    return result


def _convert_legacy_ppt_with_powerpoint(path, target):
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise ValueError("Reading legacy .ppt files requires LibreOffice or Microsoft PowerPoint on Windows.")

    script = r"""
$ErrorActionPreference = 'Stop'
$app = $null
$presentation = $null
$failure = $null
try {
    $app = New-Object -ComObject PowerPoint.Application
    $app.AutomationSecurity = 3
    $app.DisplayAlerts = 1
    $presentation = $app.Presentations.Open($env:DECKLY_PPT_SOURCE, $true, $false, $false)
    $presentation.SaveAs($env:DECKLY_PPT_TARGET, 24)
} catch {
    $failure = $_.Exception.Message
} finally {
    if ($null -ne $presentation) {
        try { $presentation.Close() } catch { if (-not $failure) { $failure = $_.Exception.Message } }
    }
    if ($null -ne $app) {
        try { $app.Quit() } catch { if (-not $failure) { $failure = $_.Exception.Message } }
    }
}
if ($failure) {
    [Console]::Error.WriteLine($failure)
    exit 1
}
"""
    environment = os.environ.copy()
    environment["DECKLY_PPT_SOURCE"] = str(path)
    environment["DECKLY_PPT_TARGET"] = str(target)
    try:
        conversion = subprocess.run(
            [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Microsoft PowerPoint conversion of the legacy .ppt file timed out.") from exc
    if conversion.returncode or not target.is_file():
        detail = (conversion.stderr or conversion.stdout).strip()
        message = "Microsoft PowerPoint could not convert this legacy .ppt file to .pptx."
        raise ValueError(f"{message} {detail}" if detail else message)


def extract(path, with_visuals=False, slide_range=None):
    """Extract source units from PPT/PPTX, PDF, or DOCX files."""
    path = Path(path)
    extension = path.suffix.casefold()
    if extension == ".pptx":
        return _extract_pptx(path, with_visuals, slide_range)
    if extension == ".pdf":
        return _extract_pdf(path, with_visuals, slide_range)
    if extension == ".docx":
        if slide_range and slide_range != (1, 1):
            raise ValueError("DOCX files are processed as one document; use the range 1–1.")
        return _extract_docx(path, with_visuals)
    if extension == ".ppt":
        converter = shutil.which("soffice") or shutil.which("libreoffice")
        with tempfile.TemporaryDirectory(prefix="deckly-ppt-convert-") as temp:
            output = Path(temp)
            converted = output / f"{path.stem}.pptx"
            if converter:
                try:
                    conversion = subprocess.run(
                        [converter, "--headless", "--convert-to", "pptx", "--outdir", str(output), str(path)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise ValueError("Legacy .ppt conversion timed out.") from exc
                if conversion.returncode or not converted.is_file():
                    raise ValueError("LibreOffice could not convert this legacy .ppt file to .pptx.")
            else:
                _convert_legacy_ppt_with_powerpoint(path, converted)
            return _extract_pptx(converted, with_visuals, slide_range)
    raise ValueError(f"Supported file types are {', '.join(sorted(SUPPORTED_EXTENSIONS))}.")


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
