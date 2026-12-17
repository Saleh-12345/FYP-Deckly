"""Recover PowerPoint compatibility graphics and normalize vector images for previews."""

import base64
import shutil
import subprocess
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops
from pptx import Presentation
from pptx.oxml.ns import qn


_COMPATIBILITY = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_METAFILES = {"image/x-emf", "image/x-wmf", "image/emf", "image/wmf"}


def _data_url(mime, blob):
    return f"data:{mime};base64,{base64.b64encode(blob).decode('ascii')}"


def compatibility_visuals(slide, page):
    """Read the graphic PowerPoint supplies for clients without its equation layout."""
    visuals = []
    for alternate in slide.shapes._spTree.iter(_COMPATIBILITY + "AlternateContent"):
        fallback = alternate.find(_COMPATIBILITY + "Fallback")
        if fallback is None:
            continue
        for reference in fallback.iter(qn("a:blip")):
            relation = reference.get(qn("r:embed"))
            if not relation or relation not in slide.part.rels or slide.part.rels[relation].is_external:
                continue
            part = slide.part.related_part(relation)
            if not part.content_type.startswith("image/"):
                continue
            visuals.append({"id": f"V{page}.{len(visuals) + 1}", "slide": page,
                            "data_url": _data_url(part.content_type, part.blob)})
    return visuals


@lru_cache(maxsize=8)
def _convert_metafiles(blobs):
    office = shutil.which("libreoffice") or shutil.which("soffice")
    if not office:
        return {}
    with TemporaryDirectory(prefix="deckly-vector-") as temp:
        work = Path(temp)
        sources = []
        for index, blob in enumerate(blobs):
            # Old decks sometimes identify EMF files as WMF.
            extension = ".emf" if blob[40:44] == b" EMF" else ".wmf"
            source = work / f"graphic-{index}{extension}"
            source.write_bytes(blob)
            sources.append(source)
        try:
            subprocess.run([office, f"-env:UserInstallation={(work / 'profile').as_uri()}",
                            "--headless", "--convert-to", "png:draw_png_Export", "--outdir", str(work),
                            *(str(path) for path in sources)], capture_output=True, timeout=90, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return {}
        return {blob: _data_url("image/png", image.read_bytes()) for blob, path in zip(blobs, sources)
                if (image := path.with_suffix(".png")).is_file()}


def browser_visuals(visuals):
    vector = {}
    for visual in visuals:
        header, _, data = visual.get("data_url", "").partition(",")
        if header.removeprefix("data:").removesuffix(";base64") in _METAFILES:
            try:
                vector[visual["id"]] = base64.b64decode(data, validate=True)
            except ValueError:
                continue
    pngs = _convert_metafiles(tuple(dict.fromkeys(vector.values()))) if vector else {}
    return [{**visual, "data_url": _crop_visual(pngs.get(vector.get(visual["id"]), visual.get("data_url", "")))}
            for visual in visuals]


@lru_cache(maxsize=128)
def _crop_visual(data_url):
    """Trim artificial page margins around exported diagrams and paired video matte bars."""
    if not data_url.startswith("data:image/"):
        return data_url
    try:
        with Image.open(BytesIO(base64.b64decode(data_url.partition(",")[2], validate=True))) as source:
            width, height = source.size
            if min(width, height) < 64 or getattr(source, "is_animated", False):
                return data_url
            rgba = source.convert("RGBA")
            rgb = Image.new("RGB", source.size, "white")
            rgb.paste(rgba, mask=rgba.getchannel("A"))
            corners = [rgb.getpixel((x, y)) for x in (0, width - 1) for y in (0, height - 1)]
            if all(min(pixel) >= 245 for pixel in corners):
                mask = ImageChops.difference(rgb, Image.new("RGB", rgb.size, "white")).convert("L")
                bounds = mask.point(lambda pixel: 255 if pixel > 22 else 0).getbbox()
                if bounds:
                    x1, y1, x2, y2 = bounds
                    gap = max(5, round(min(x2 - x1, y2 - y1) * .035))
                    bounds = (max(0, x1 - gap), max(0, y1 - gap), min(width, x2 + gap), min(height, y2 + gap))
            elif all(max(pixel) <= 20 for pixel in corners):
                def dark_row(y):
                    return all(max(rgb.getpixel((x, y))) <= 20 for x in range(0, width, max(1, width // 40)))
                limit = height // 4
                top = next((y for y in range(limit) if not dark_row(y)), None)
                bottom = next((y for y in range(limit) if not dark_row(height - 1 - y)), None)
                bounds = (0, top, width, height - bottom) if top and bottom and min(top, bottom) >= height * .03 else None
            else:
                bounds = None
            if bounds and (bounds[2] - bounds[0]) * (bounds[3] - bounds[1]) < width * height * .88:
                stream = BytesIO()
                source.crop(bounds).save(stream, format="PNG")
                return _data_url("image/png", stream.getvalue())
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return data_url


def restore_visuals(visuals, original, slide_range):
    if not original or original.suffix.casefold() != ".pptx" or not original.is_file():
        return browser_visuals(visuals)
    first, last = slide_range
    return browser_visuals([*visuals, *_saved_compatibility(original, original.stat().st_mtime_ns,
                                                           first, last, frozenset(v["id"] for v in visuals))])


@lru_cache(maxsize=8)
def _saved_compatibility(original, _modified_at, first, last, known):
    # Older benchmark snapshots skipped these pictures. Recover them without changing source IDs.
    slides = Presentation(str(original)).slides
    return [visual for page in range(first, min(last, len(slides)) + 1)
            for visual in compatibility_visuals(slides[page - 1], page) if visual["id"] not in known]
