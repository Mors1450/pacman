"""Independent read-backs (blueprint 188: done vs verified) for moves, renames, new Word/Excel files and zips - checked on disk
after the tool says it worked, on real files."""
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from pacman_ai.core.verifyact import Verifier


class MoreChecks(unittest.TestCase):
    def setUp(self):
        self.v = Verifier()
        self.d = Path(tempfile.mkdtemp())

    def test_move_and_rename(self):
        src, dst = self.d / "a.txt", self.d / "b.txt"
        dst.write_text("x")
        self.assertEqual(self.v.check("fs.move", {}, f"moved {src} -> {dst} (checked: it's there and gone from where it was)")[0], True)
        src.write_text("still here")
        self.assertEqual(self.v.check("fs.move", {}, f"moved {src} -> {dst} (checked: ...)")[0], False)   # the tool's word isn't enough
        (self.d / "new.txt").write_text("x")
        self.assertTrue(self.v.check("fs.rename", {}, f"renamed old.txt -> new.txt in {self.d} (checked)")[0])
        self.assertFalse(self.v.check("fs.rename", {}, f"renamed old.txt -> gone.txt in {self.d} (checked)")[0])

    def test_write_verification_rejects_truncated_prefix(self):
        p = self.d / "partial.txt"
        expected = "A" * 80 + "complete payload"
        p.write_text(expected[:60], encoding="utf-8")
        ok, why = self.v.check("fs.write", {"path": str(p), "content": expected}, f"wrote {len(expected)} chars to {p}")
        self.assertFalse(ok)
        self.assertIn("contents don't match", why)
        p.write_text(expected, encoding="utf-8")
        self.assertTrue(self.v.check("fs.write", {"path": str(p), "content": expected}, f"wrote {len(expected)} chars to {p}")[0])

    def test_new_office_files_and_zips(self):
        from pacman_ai.computer import docwriter, xlsxwriter_min
        doc, sheet = self.d / "n.docx", self.d / "s.xlsx"
        docwriter.create(str(doc), "", "n")
        xlsxwriter_min.write(str(sheet), {"Sheet1": [["a"]]})
        self.assertTrue(self.v.check("doc.create", {"path": str(doc)}, f"Created {doc}")[0])
        self.assertTrue(self.v.check("sheet.create", {"path": str(sheet)}, f"Created {sheet} (checked: it opens).")[0])
        fake = self.d / "fake.docx"
        fake.write_text("not a zip")
        self.assertFalse(self.v.check("doc.create", {"path": str(fake)}, f"Created {fake}")[0])
        z = self.d / "f.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("a.txt", "x")
        self.assertTrue(self.v.check("files.zip", {}, f"Zipped 1 file(s) (0.0 MB) into {z} - checked: it opens and lists all 1.")[0])
        os.remove(z)
        self.assertFalse(self.v.check("files.zip", {}, f"Zipped 1 file(s) (0.0 MB) into {z} - checked: it opens and lists all 1.")[0])


if __name__ == "__main__":
    unittest.main()


class AppendAndLineEndings(unittest.TestCase):
    """The exact-content write check (3e650e8) must not fail an APPEND (the file holds more than what was added) or a write
    whose line endings Windows text mode changed."""
    def setUp(self):
        self.v = Verifier()
        self.d = Path(tempfile.mkdtemp())

    def test_append_to_a_file_that_already_had_text(self):
        p = self.d / "log.txt"
        p.write_text("first line\nsecond line\n", encoding="utf-8")
        ok, why = self.v.check("fs.append", {"path": str(p), "content": "second line", "line": True}, f"appended to {p}")
        self.assertTrue(ok, why)
        ok, why = self.v.check("fs.append", {"path": str(p), "content": "never added"}, f"appended to {p}")
        self.assertFalse(ok)
        self.assertIn("doesn't end with", why)

    def test_line_endings_are_lines_but_text_must_match(self):
        p = self.d / "w.txt"
        p.write_bytes(b"a\r\r\nb")                                 # what text mode makes of 'a\r\nb' on Windows
        self.assertTrue(self.v.check("fs.write", {"path": str(p), "content": "a\r\nb"}, f"wrote 4 chars to {p}")[0])
        self.assertFalse(self.v.check("fs.write", {"path": str(p), "content": "a\r\nc"}, f"wrote 4 chars to {p}")[0])
