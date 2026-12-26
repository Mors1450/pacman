"""Spreadsheets (blueprint 350): a real .xlsx written with the standard library, read back, and checked; the money export."""
import zipfile
from pathlib import Path

from base import PMCase
from pacman_ai.computer import xlsxwriter_min as X
from pacman_ai.core import offline


class Xlsx(PMCase):
    def test_write_and_read_back(self):
        p = str(Path(self.home) / "t.xlsx")
        X.write(p, {"Data": [["Name", "Amount"], ["Tea & <cake>", 3.5], ["Rent", 1200]], "Empty": [["Only header"]]})
        self.assertTrue(zipfile.is_zipfile(p))
        back = X.verify(p)
        self.assertEqual(back["Data"], [["Name", "Amount"], ["Tea & <cake>", 3.5], ["Rent", 1200.0]])
        with zipfile.ZipFile(p) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn('<c r="A1" s="1" t="inlineStr">', sheet)              # header row bold
        self.assertIn('<c r="B3"><v>1200</v></c>', sheet)                     # numbers stored as numbers
        self.assertIn('state="frozen"', sheet)
        try:
            import openpyxl                                                   # an independent reader, where installed
        except ImportError:
            return
        wb = openpyxl.load_workbook(p)
        self.assertEqual(wb["Data"]["B3"].value, 1200)
        self.assertTrue(wb["Data"]["A1"].font.b)

    def test_money_export(self):
        app = self.make_app()
        app.money.add("12.50", "Coffee shop", "dining")
        app.money.add("40", "Groceries store", "groceries")
        out = app.money.export_xlsx(str(Path(self.home) / "out"))
        self.assertIn("2 transaction(s)", out)
        self.assertIn("checked by reading it back", out)
        f = next((Path(self.home) / "out").glob("Money *.xlsx"))
        back = X.verify(str(f))
        self.assertEqual(back["Transactions"][0], ["Date", "Description", "Category", "Amount"])
        self.assertEqual(sorted(r[1] for r in back["Summary"][1:]), [12.5, 40.0])

    def test_phrases(self):
        self.assertEqual(offline.intent("export my spending to excel"), {"tool": "money.export", "args": {}})
        self.assertEqual(offline.intent("make a spreadsheet of my expenses for last month"), {"tool": "money.export", "args": {"month": "last"}})
