"""Receipt reading (blueprint 499): rules over SAMPLE OCR text (labelled); the OCR engine itself is the Windows one on CI."""
from base import PMCase
from pacman_ai.core import offline
from pacman_ai.intel import receipts as R

GROCERY = """FRESHMART GROCERY
123 Main St
2026-12-20 14:03
Milk 2L        3.49
Bread          2.99
SUBTOTAL       6.48
TAX            0.52
TOTAL          7.00
CASH          10.00
CHANGE         3.00"""
CAFE = "Bean There Cafe\n12/03/26\nLatte 4.50\nMuffin 3.25\nAmount due $7.75\nTip 1.00"
UNLABELLED = "Corner Shop\nitem 2.50\nitem 12.25\nitem 1.00"
EURO = "Bäckerei Schmidt\n20.12.2026\nGesamt\nTOTAL EUR 1.234,56"


class Receipts(PMCase):
    def test_labelled_totals_dates_and_guesses(self):
        r = R.parse(GROCERY)
        self.assertEqual((r["merchant"], r["date"], r["total"], r["confidence"]), ("FRESHMART GROCERY", "2026-12-20", 7.00, "high"))
        r = R.parse(CAFE)
        self.assertEqual((r["date"], r["total"], r["confidence"]), ("2026-12-03", 7.75, "high"))     # not the tip line
        r = R.parse(UNLABELLED)
        self.assertEqual((r["total"], r["confidence"]), (12.25, "low"))
        self.assertEqual(R.parse(EURO)["total"], 1234.56)
        self.assertEqual(R.parse(EURO)["date"], "2026-12-20")

    def test_read_never_records(self):
        app = self.make_app()
        before = app.db.query("SELECT COUNT(*) AS n FROM ledger")[0]["n"]
        out = R.read("r.png", ocr=lambda p: GROCERY)                        # FAKE OCR returning the sample text
        self.assertIn("Total: 7.00 - from the line 'TOTAL          7.00'", out)
        self.assertIn("Nothing was recorded yet", out)
        self.assertEqual(app.db.query("SELECT COUNT(*) AS n FROM ledger")[0]["n"], before)
        self.assertIn("a GUESS", R.read("r.png", ocr=lambda p: UNLABELLED))
        self.assertIn("couldn't find an amount", R.read("r.png", ocr=lambda p: "blurry"))

    def test_one_line_ocr(self):
        # what the real Windows OCR returned for the rendered receipt (CI-Windows run 51613363542)
        r = R.parse("FRESHMART GROCERY 2026-12-20 Milk 3.49 Bread 2.99 TAX 0.52 TOTAL 7.00")
        self.assertEqual((r["merchant"], r["date"], r["total"], r["confidence"]), ("FRESHMART GROCERY", "2026-12-20", 7.00, "high"))

    def test_ocr_spacing_and_letter_o(self):
        self.assertEqual(R.parse("SHOP\nTOTAL 7. 00")["total"], 7.00)
        self.assertEqual(R.parse("SHOP\nTOTAL 1O.5O")["total"], 10.50)

    def test_phrases(self):
        self.assertEqual(offline.intent("read this receipt receipt.jpg"), {"tool": "receipt.read", "args": {"path": "receipt.jpg"}})


import os
import unittest


@unittest.skipUnless(os.name == "nt", "Windows OCR")
class RealWindowsOcr(PMCase):
    """CI-Windows: a receipt rendered as a real picture, read by the real Windows OCR engine, then parsed."""
    def test_rendered_receipt(self):
        from PIL import Image, ImageDraw, ImageFont
        from pathlib import Path
        img = Image.new("RGB", (900, 520), "white")
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.load_default(size=40)
        except TypeError:
            self.skipTest("this Pillow can't size its default font")
        for i, line in enumerate(("FRESHMART GROCERY", "2026-12-20", "Milk 3.49", "Bread 2.99", "TAX 0.52", "TOTAL 7.00")):
            d.text((40, 30 + i * 75), line, fill="black", font=font)
        p = Path(self.home) / "receipt.png"
        img.save(p)
        from pacman_ai.intel import vision
        try:
            text = vision.ocr(str(p))
        except RuntimeError as e:                                        # no OCR language pack on this machine
            self.skipTest(f"Windows OCR unavailable: {e}")
        out = R.read(str(p), ocr=lambda _p: text)
        self.assertIn("Total: 7.00", out, "OCR read: " + repr(text))      # show what the engine saw (CI-Windows run 51606927858)
