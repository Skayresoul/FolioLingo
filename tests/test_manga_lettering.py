from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf as fitz

from manga_translator.lettering import export_text_pdf

class TextPDFTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "translated.pdf"

    def test_preserves_source_numbers_and_sparse_pages(self):
        export_text_pdf([(2, "Привет!\nКак дела?"), (5, ""), (11, "Last page.")], self.path)
        with fitz.open(self.path) as doc:
            self.assertEqual(len(doc), 3)
            self.assertEqual(doc.get_toc(), [[1, "2", 1], [1, "5", 2], [1, "11", 3]])
            self.assertIn("Привет!\nКак дела?", doc[0].get_text())
            self.assertEqual(doc[1].get_text().strip(), "5")
            self.assertIn("Last page.", doc[2].get_text())
            self.assertFalse(any(p.get_images() or p.get_drawings() for p in doc))

    def test_script_fallback_bidi_and_escape(self):
        text = '你好！\nこんにちは！\n안녕하세요\nمرحبا بالعالم\nשלום עולם\nПривет!\n<b>Hi</b> & <img src="missing">'
        export_text_pdf([(8, text)], self.path)
        with fitz.open(self.path) as doc:
            self.assertEqual(len(doc), 1)
            page = doc[0]
            self.assertFalse(page.get_links() or page.get_images())
            self.assertIn("こんにちは", page.get_text())
            self.assertIn("Привет", page.get_text())
            self.assertIn("<b>Hi</b> &", page.get_text())
            self.assertFalse(any(char[1] == 0 for run in page.get_texttrace()
                                 for char in run["chars"]))
            self.assertTrue(any(b[0] > 180 for b in page.get_text("words")))
            self.assertTrue(any(c < 180 for c in page.get_pixmap().samples))

    def test_reflows_and_wraps_without_losing_lines(self):
        story = "\n".join(f"Line {i}." for i in range(137))
        export_text_pdf([(9, story), (12, "W"*400), (18, "正文" * 950)], self.path)
        with fitz.open(self.path) as doc:
            self.assertGreater(len(doc), 6)
            text = "".join(p.get_text() for p in doc)
            self.assertEqual(text.count("Line "), 137)
            self.assertEqual(text.count("W"), 400)
            self.assertEqual(text.count("正"), 950)
            self.assertEqual(len(doc.get_toc()), 3)
            for _, title, page in doc.get_toc():
                self.assertEqual(doc[page-1].get_text().splitlines()[0], title)
            for page in doc:
                for x, y, r, b, *_ in page.get_text("words"):
                    self.assertTrue(0 <= x < r <= page.rect.width and 0 <= y < b <= page.rect.height)

    def test_failed_export_does_not_replace_existing_file(self):
        self.path.write_bytes(b"original")
        for invalid in [[], [(0, "invalid")], [(1, "\u0378")]]:
            with self.assertRaises(ValueError):
                export_text_pdf(invalid, self.path)
            self.assertEqual(self.path.read_bytes(), b"original")
