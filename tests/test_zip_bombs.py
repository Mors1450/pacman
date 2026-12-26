"""Blueprint 365: a .docx/.pptx/.xlsx is a zip, and a tiny one can expand to gigabytes. Pakman's document readers refuse a
part that would expand past 64 MB (or parts that add up past it) instead of filling memory. Real zip files, built here."""
import os
import tempfile
import time
import unittest
import zipfile

from pacman_ai.computer import docs
from pacman_ai.util import zip_read


def make(path, members):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, size_mb in members.items():
            with z.open(name, "w", force_zip64=True) as f:
                chunk = b"\0" * (1024 * 1024)
                for _ in range(size_mb):
                    f.write(chunk)
    return path


class Bombs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pm-bomb-")

    def test_docx_that_expands_past_the_limit_is_refused_quickly(self):
        p = make(os.path.join(self.d, "bomb.docx"), {"word/document.xml": 80})
        self.assertLess(os.path.getsize(p), 1024 * 1024)                     # under 1 MB on disk
        t0 = time.time()
        with self.assertRaises(ValueError) as e:
            docs.read(p)
        self.assertIn("zip bomb", str(e.exception))
        self.assertLess(time.time() - t0, 2)                                  # refused from the header, not after inflating
        with self.assertRaises(ValueError):
            docs.tables_from_docx(p)

    def test_pptx_parts_adding_up_past_the_limit(self):
        p = make(os.path.join(self.d, "deck.pptx"), {f"ppt/slides/slide{i}.xml": 30 for i in (1, 2, 3)})
        with self.assertRaises(ValueError) as e:
            docs.read(p)
        self.assertIn("in total", str(e.exception))

    def test_normal_documents_still_read(self):
        p = os.path.join(self.d, "ok.docx")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Hello homework</w:t></w:r></w:p></w:document>")
        self.assertIn("Hello homework", docs.read(p))
        with zipfile.ZipFile(p) as z:
            self.assertEqual(zip_read(z, "word/document.xml")[:11], b"<w:document")

    def test_xlsx_and_pptx_readers_use_the_same_guard(self):
        from pacman_ai.computer import pptxwriter_min, xlsxwriter_min
        x = make(os.path.join(self.d, "big.xlsx"), {"xl/workbook.xml": 70})
        with self.assertRaises(ValueError):
            xlsxwriter_min.verify(x)
        p = make(os.path.join(self.d, "big2.pptx"), {"ppt/slides/slide1.xml": 70})
        with self.assertRaises(ValueError):
            pptxwriter_min.read_back(p)
