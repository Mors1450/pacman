"""Editing EXISTING Office files without Office: replace text in .docx/.pptx, append to .docx, read/set .xlsx cells. Each
edit keeps a backup, rewrites only the changed parts, and reads the change back. Files are real; where python-docx /
openpyxl / python-pptx are installed they read the result independently (they are not used to write anything)."""
import os
import unittest
import zipfile
from pathlib import Path

from base import PMCase

from pacman_ai.computer import docwriter, officeedit as E, pptxwriter_min, xlsxwriter_min

try:
    import docx  # noqa: F401
    import openpyxl  # noqa: F401
    import pptx  # noqa: F401
    INDEPENDENT = True
except ImportError:  # pragma: no cover
    INDEPENDENT = False


class Word(PMCase):
    def doc(self):
        p = Path(self.home) / "report.docx"
        docwriter.create(str(p), "# Quarterly report\n\nRevenue grew in Q3 for the team.\n\n- Owner: Sam", "Quarterly report")
        return p

    def test_replace_and_append_with_backup_and_read_back(self):
        p = self.doc()
        before = {i.filename: i.CRC for i in zipfile.ZipFile(p).infolist()}
        out = E.replace_text(str(p), "Q3", "Q4")
        self.assertIn("Replaced 1 occurrence(s) of 'Q3' with 'Q4'", out)
        backup = out.rsplit("Backup of the original: ", 1)[1]
        self.assertTrue(os.path.isfile(backup))
        self.assertTrue(any("Q3" in t for t in E._paragraph_texts(zipfile.ZipFile(backup).read("word/document.xml").decode(), "w:p", "w:t")))
        after = {i.filename: i.CRC for i in zipfile.ZipFile(p).infolist()}
        self.assertEqual({k for k in before if before[k] != after[k]}, {"word/document.xml"})   # nothing else touched
        self.assertIn("Added 2 paragraph(s)", E.append_paragraph(str(p), "Next steps: hire two people.\nReview in January."))
        self.assertIn("'Q9' isn't in report.docx", E.replace_text(str(p), "Q9", "Q10"))
        if INDEPENDENT:
            import docx
            texts = [x.text for x in docx.Document(str(p)).paragraphs]
            self.assertIn("Revenue grew in Q4 for the team.", texts)
            self.assertEqual(texts[-2:], ["Next steps: hire two people.", "Review in January."])

    def test_phrase_split_across_runs_and_special_characters(self):
        p = Path(self.home) / "split.docx"
        p.write_bytes(b"")
        body = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p>'
                '<w:r><w:rPr><w:b/></w:rPr><w:t>Dear Mr </w:t></w:r><w:r><w:t>Smi</w:t></w:r><w:r><w:t>th &amp; co,</w:t></w:r>'
                '</w:p><w:sectPr/></w:body></w:document>')
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            z.writestr("word/document.xml", body)
        self.assertIn("Replaced 1", E.replace_text(str(p), "Mr Smith & co", "Ms Jones <Ltd>"))
        texts = E._paragraph_texts(zipfile.ZipFile(p).read("word/document.xml").decode(), "w:p", "w:t")
        self.assertEqual(texts, ["Dear Ms Jones <Ltd>,"])
        self.assertIn("<w:sectPr/>", zipfile.ZipFile(p).read("word/document.xml").decode())

    def test_refusals(self):
        p = Path(self.home) / "old.doc"
        p.write_text("not a zip")
        for bad, why in ((str(p), "isn't a .docx"), (str(Path(self.home) / "missing.docx"), "doesn't exist"),
                         (str(Path(self.home) / "~$lock.docx"), "doesn't exist")):
            with self.assertRaises(E.OfficeEditError) as e:
                E.replace_text(bad, "a", "b")
            self.assertIn(why, str(e.exception))
        fake = Path(self.home) / "fake.docx"
        fake.write_text("not a zip")
        with self.assertRaises(E.OfficeEditError) as e:
            E.replace_text(str(fake), "a", "b")
        self.assertIn("isn't a valid Office file", str(e.exception))


class Excel(PMCase):
    def book(self):
        p = Path(self.home) / "budget.xlsx"
        xlsxwriter_min.write(str(p), {"Budget": [["Item", "Cost"], ["Rent", 900], ["Food", 300]], "Notes": [["hello"]]})
        return p

    def test_read_set_existing_new_cell_new_row_and_other_sheet(self):
        p = self.book()
        self.assertEqual(E.get_cell(str(p), "B2"), "900")
        self.assertIn("Set Budget!B2 to '950'", E.set_cell(str(p), "b2", "950"))
        self.assertIn("Set Budget!C2 to 'monthly'", E.set_cell(str(p), "C2", "monthly"))          # new cell in a row
        self.assertIn("Set Budget!A10 to 'Total'", E.set_cell(str(p), "A10", "Total"))             # new row after the rest
        self.assertIn("Set Budget!A5 to 'Phone'", E.set_cell(str(p), "A5", "Phone"))              # new row in between
        self.assertIn("Set Notes!A1 to 'bye'", E.set_cell(str(p), "A1", "bye", "notes"))
        self.assertEqual(E.get_cell(str(p), "A1", "Notes"), "bye")
        self.assertEqual(E.get_cell(str(p), "A1"), "Item")                                          # first sheet untouched
        with self.assertRaises(E.OfficeEditError):
            E.set_cell(str(p), "B2", "1", "Nope")
        with self.assertRaises(E.OfficeEditError):
            E.set_cell(str(p), "2B", "1")
        if INDEPENDENT:
            import openpyxl
            wb = openpyxl.load_workbook(str(p))
            ws = wb["Budget"]
            self.assertEqual(ws["B2"].value, 950)
            self.assertEqual(ws["C2"].value, "monthly")
            self.assertEqual(ws["A5"].value, "Phone")
            self.assertEqual(ws["A10"].value, "Total")
            self.assertEqual(ws["A3"].value, "Food")
            self.assertEqual(wb["Notes"]["A1"].value, "bye")

    def test_openpyxl_made_workbook_with_shared_strings(self):
        if not INDEPENDENT:
            self.skipTest("openpyxl not installed")
        import openpyxl
        p = Path(self.home) / "theirs.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Data"
        ws["A1"], ws["B1"], ws["B2"] = "Name", "Score", "=1+1"
        wb.save(str(p))
        self.assertEqual(E.get_cell(str(p), "A1"), "Name")
        E.set_cell(str(p), "A2", "Alex")
        wb2 = openpyxl.load_workbook(str(p))
        self.assertEqual(wb2["Data"]["A2"].value, "Alex")
        self.assertEqual(wb2["Data"]["B2"].value, "=1+1")                                           # formula left alone
        self.assertIn('fullCalcOnLoad="1"', zipfile.ZipFile(p).read("xl/workbook.xml").decode())


class PowerPoint(PMCase):
    def test_replace_in_slides(self):
        p = Path(self.home) / "deck.pptx"
        pptxwriter_min.write(str(p), [{"title": "Plan for 2026", "bullets": ["Grow in 2026", "Hire"]},
                                      {"title": "Risks", "bullets": ["Budget 2026"]}], "Plan")
        out = E.replace_text(str(p), "2026", "2027")
        self.assertIn("Replaced 3 occurrence(s)", out)
        back = pptxwriter_min.read_back(str(p))
        self.assertEqual(back[0]["title"], "Plan for 2027")
        self.assertIn("Budget 2027", back[1]["bullets"])
        if INDEPENDENT:
            import pptx
            texts = [sh.text_frame.text for s in pptx.Presentation(str(p)).slides for sh in s.shapes if sh.has_text_frame]
            self.assertFalse(any("2026" in t for t in texts), texts)


class BareNames(PMCase):
    def test_found_in_documents_and_ambiguity_refused(self):
        import os
        from unittest import mock
        home = Path(self.home) / "userhome"                         # never the real user folder
        patch = mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)})
        patch.start()
        self.addCleanup(patch.stop)
        for d in ("Documents", "Desktop"):
            (home / d).mkdir(parents=True, exist_ok=True)
        docwriter.create(str(home / "Documents" / "only-here.docx"), "alpha beta")
        self.assertIn("Replaced 1", E.replace_text("only-here.docx", "alpha", "gamma"))
        for d in ("Documents", "Desktop"):
            docwriter.create(str(home / d / "twice.docx"), "x")
        with self.assertRaises(E.OfficeEditError) as e:
            E.replace_text("twice.docx", "x", "y")
        self.assertIn("more than one twice.docx", str(e.exception))


class Tools(PMCase):
    def test_registered_with_risk(self):
        app = self.make_app()
        for name, risk in (("doc.replace", 2), ("doc.append", 2), ("sheet.set_cell", 2), ("sheet.get_cell", 0)):
            self.assertEqual(app.registry.get(name).risk, risk, name)


if __name__ == "__main__":
    unittest.main()
