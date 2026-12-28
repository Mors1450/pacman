"""Reading a whole sheet and adding a row to an EXISTING Excel file (computer/officeedit.read_sheet / append_row). Real
.xlsx files; openpyxl (when installed) reads the result independently - it writes nothing here."""
import unittest
from pathlib import Path

from base import PMCase

from pacman_ai.computer import officeedit as E, xlsxwriter_min
from pacman_ai.core import offline

try:
    import openpyxl
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


class Rows(PMCase):
    def book(self, rows=None):
        p = Path(self.home) / "expenses.xlsx"
        xlsxwriter_min.write(str(p), {"Spending": rows if rows is not None else [["Date", "What", "Cost"], ["1 Dec", "tea", 2]],
                                      "Other": [["x"]]})
        return p

    def test_read_shows_rows_and_columns(self):
        out = E.read_sheet(str(self.book()))
        self.assertIn("Spending (2 rows used)", out)
        self.assertIn("A | B | C", out)
        self.assertIn("   2 1 Dec | tea | 2", out)
        self.assertIn("x", E.read_sheet(str(self.book()), "other"))

    def test_add_row_goes_under_the_last_row_and_reads_back(self):
        p = self.book()
        out = E.append_row(str(p), "27 Dec, coffee, 4.50")
        self.assertIn("Added row 3", out)
        self.assertIn("Backup:", out)
        out = E.append_row(str(p), ["28 Dec", "", "3"])                        # an empty cell is left empty
        self.assertIn("Added row 4", out)
        if HAVE:
            ws = openpyxl.load_workbook(p)["Spending"]
            self.assertEqual([[c.value for c in r] for r in ws.iter_rows()],
                             [["Date", "What", "Cost"], ["1 Dec", "tea", 2], ["27 Dec", "coffee", 4.5], ["28 Dec", None, 3]])
            self.assertEqual(openpyxl.load_workbook(p)["Other"]["A1"].value, "x")      # the other sheet is untouched

    def test_empty_sheet_starts_at_row_1(self):
        p = self.book(rows=[])
        self.assertIn("is empty", E.read_sheet(str(p)))
        self.assertIn("Added row 1", E.append_row(str(p), "a, b"))
        self.assertEqual(E.get_cell(str(p), "B1"), "b")

    @unittest.skipUnless(HAVE, "openpyxl")
    def test_formula_total_row_is_kept(self):
        p = Path(self.home) / "tot.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["What", "Cost"])
        ws.append(["tea", 2])
        ws["B4"] = "=SUM(B2:B3)"
        wb.save(p)
        self.assertIn("=SUM(B2:B3)", E.read_sheet(str(p)))
        self.assertIn("Added row 5", E.append_row(str(p), "cake, 3"))       # below the total, never over it
        ws = openpyxl.load_workbook(p).active
        self.assertEqual(ws["B4"].value, "=SUM(B2:B3)")
        self.assertEqual((ws["A5"].value, ws["B5"].value), ("cake", 3))

    def test_refuses_nothing_and_missing_files(self):
        p = self.book()
        with self.assertRaises(E.OfficeEditError):
            E.append_row(str(p), " , ")
        with self.assertRaises(Exception):
            E.append_row(str(Path(self.home) / "nope.xlsx"), "a")

    def test_phrases_and_tools(self):
        self.assertEqual(offline.intent("add a row 27 Dec, coffee, 4.50 to expenses.xlsx"),
                         {"tool": "sheet.add_row", "args": {"path": "expenses.xlsx", "values": "27 Dec, coffee, 4.50", "sheet": ""}})
        self.assertEqual(offline.intent("add to budget.xlsx: rent, 900")["args"]["values"], "rent, 900")
        self.assertEqual(offline.intent("what's in expenses.xlsx")["tool"], "sheet.read")
        app = self.make_app()
        self.assertEqual(app.registry.get("sheet.add_row").risk, 2)
        p = self.book()
        out = app.registry.get("sheet.read").fn(path=str(p))
        self.assertIn("tea", out)


if __name__ == "__main__":
    unittest.main()
