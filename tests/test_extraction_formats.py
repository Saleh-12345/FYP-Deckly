import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.pipeline.extract import extract


class ExtractionFormatTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_pdf_extracts_text_and_respects_page_range(self):
        path = self.root / "lecture.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 72 720 Td (Recognized PDF text) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
        with path.open("wb") as target:
            writer.write(target)

        units, terms, visuals, warning = extract(path, with_visuals=True, slide_range=(2, 2))

        self.assertEqual([unit["id"] for unit in units], ["S2.1"])
        self.assertEqual(units[0]["text"], "Recognized PDF text")
        self.assertEqual(terms, [])
        self.assertEqual(visuals, [])
        self.assertIsNone(warning)

    def test_pdf_without_selectable_text_returns_page_placeholder(self):
        path = self.root / "scanned.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with path.open("wb") as target:
            writer.write(target)

        units, _, _, warning = extract(path, with_visuals=True)

        self.assertIn("scanned images are not OCR-processed", units[0]["text"])
        self.assertIsNotNone(warning)

    def test_docx_extracts_paragraphs_tables_and_bold_terms(self):
        path = self.root / "lecture.docx"
        document = Document()
        document.core_properties.title = "Lecture title"
        paragraph = document.add_paragraph()
        paragraph.add_run("Paragraph text with ")
        paragraph.add_run("important concept").bold = True
        cells = document.add_table(rows=1, cols=2).rows[0].cells
        cells[0].text = "Term"
        cells[1].text = "Definition"
        document.save(path)

        units, terms, visuals, warning = extract(path, with_visuals=True)

        self.assertEqual([unit["id"] for unit in units], ["S1.1", "S1.2"])
        self.assertEqual(units[0]["title"], "Lecture title")
        self.assertEqual(units[1]["text"], "Term | Definition")
        self.assertIn("important concept", terms)
        self.assertEqual(visuals, [])
        self.assertIsNone(warning)

    def test_legacy_ppt_reports_missing_libreoffice(self):
        path = self.root / "legacy.ppt"
        path.write_bytes(b"not parsed without a converter")
        with patch("app.pipeline.extract.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "requires LibreOffice or Microsoft PowerPoint"):
                extract(path)

    def test_legacy_ppt_uses_powerpoint_when_libreoffice_is_missing(self):
        path = self.root / "legacy.ppt"
        path.write_bytes(b"legacy presentation")

        def fake_conversion(command, **kwargs):
            Path(kwargs["env"]["DECKLY_PPT_TARGET"]).write_bytes(b"converted presentation")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        def executable(name):
            return "powershell.exe" if name == "powershell.exe" else None

        with patch("app.pipeline.extract.shutil.which", side_effect=executable), \
                patch("app.pipeline.extract.subprocess.run", side_effect=fake_conversion) as convert, \
                patch("app.pipeline.extract._extract_pptx", return_value=([], [], [], None)) as read:
            result = extract(path, with_visuals=True)

        self.assertEqual(result, ([], [], [], None))
        self.assertIn("-Command", convert.call_args.args[0])
        self.assertEqual(read.call_args.args[1:], (True, None))


if __name__ == "__main__":
    unittest.main()
