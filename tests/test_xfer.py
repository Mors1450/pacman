"""Cross-app transfer (core/xfer.py, xfer.copy): the value next to a label is found in the source, put in the destination
and read back there. Real files; windows are FAKE element lists (labelled) - real Edge -> Notepad is in test_xfer_win.py."""
import os
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase

from pacman_ai.core import offline
from pacman_ai.core import xfer as X


class Picking(unittest.TestCase):
    def test_label_forms(self):
        self.assertEqual(X.pick_from_texts(["Order number: ORD-48213", "Total: $12"], "order number").value, "ORD-48213")
        self.assertEqual(X.pick_from_texts(["Tracking number", "1Z999AA10123456784", "Ship to"], "tracking number").value,
                         "1Z999AA10123456784")                                     # label alone: the next text
        self.assertEqual(X.pick_from_texts(["The total is $41.50."], "the total").value, "$41.50")
        with self.assertRaises(X.XferError) as e:
            X.pick_from_texts(["Total: $1", "Total: $2"], "total")
        self.assertIn("different values", str(e.exception))
        with self.assertRaises(X.XferError):
            X.pick_from_texts(["nothing here"], "order number")

    def test_window_source_never_reads_passwords_and_says_which_window(self):
        wins = lambda: [(1, "Order 1 - Microsoft Edge"), (2, "Untitled - Notepad")]
        els = {1: [{"type": "Text", "name": "Order number: ORD-1"}, {"type": "Edit", "name": "Password", "value": "Order number: SECRET", "password": True}]}
        p = X.read_source("window:order", "order number", windows=wins, elements=lambda h: els[h])
        self.assertEqual((p.value, p.where), ("ORD-1", "'Order 1 - Microsoft Edge'"))
        with self.assertRaises(X.XferError):
            X.read_source("window:excel", "x", windows=wins, elements=lambda h: [])
        wins2 = lambda: [(1, "a - Notepad"), (2, "b - Notepad")]
        with self.assertRaises(X.XferError) as e:
            X.read_source("window:notepad", "", windows=wins2, elements=lambda h: [])
        self.assertIn("several windows", str(e.exception))


class Files(PMCase):
    def test_file_to_file_through_the_tool_and_phrases(self):
        home = Path(self.home) / "u"
        (home / "Documents").mkdir(parents=True)
        from pacman_ai import paths
        for p in (mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}),
                  mock.patch.object(paths, "known_folder", lambda n: home / n.capitalize())):
            p.start()
            self.addCleanup(p.stop)
        (home / "Documents" / "invoice.txt").write_text("Invoice 7\nTotal: $41.50\nThanks", encoding="utf-8")
        (home / "Documents" / "notes.txt").write_text("my notes", encoding="utf-8")
        app = self.make_app()
        out = app.registry.get("xfer.copy").fn(source="file:invoice.txt", what="total", dest="file:notes.txt")
        self.assertIn("Copied the total '$41.50'", out)
        self.assertIn("read from: \"Total: $41.50\"", out)
        self.assertIn("Checked:", out)
        self.assertEqual((home / "Documents" / "notes.txt").read_text(encoding="utf-8"), "my notes\n$41.50\n")
        with self.assertRaises(RuntimeError) as e:                                  # a failed step, never a 'done' one
            app.registry.get("xfer.copy").fn(source="file:invoice.txt", what="order number", dest="file:notes.txt")
        self.assertIn("Nothing was copied", str(e.exception))
        from pacman_ai.ext.registry import CallContext

        class Yes:                                                                # you said yes; the step itself fails
            def request(self, req):
                return True
        res = app.registry.call("xfer.copy", {"source": "file:invoice.txt", "what": "order number", "dest": "file:notes.txt"},
                                CallContext(approver=Yes()))
        self.assertFalse(res.ok)
        self.assertIn("Nothing was copied", str(res.output))
        level, why = app.registry.get("xfer.copy").risk({"source": "file:invoice.txt", "what": "total", "dest": "file:notes.txt"})
        self.assertGreaterEqual(level, 2)
        self.assertIn("notes.txt", why)
        self.assertIn("Documents", why)                                             # judged by the file it really means
        level, why = app.registry.get("xfer.copy").risk({"source": "file:invoice.txt", "what": "total", "dest": "file:brand-new.txt"})
        self.assertEqual(level, 2)                                                  # a new name lands on your Desktop: an
        self.assertIn("Desktop", why)                                               # ordinary write, not the current folder
        self.assertIn("brand-new.txt", why)                                         # a long path keeps its file name
        level, why = app.registry.get("xfer.copy").risk({"source": "file:invoice.txt", "what": "total",
                                                         "dest": "file:" + str(home / ("d" * 120) / "deep.txt")})
        self.assertTrue(why.endswith("deep.txt"), why)
        i = offline.intent
        self.assertEqual(i("copy the order number from the order page into notepad")["args"],
                         {"source": "window:order page", "what": "order number", "dest": "window:notepad"})
        self.assertEqual(i("put the total from invoice.txt into notes.txt")["args"],
                         {"source": "file:invoice.txt", "what": "total", "dest": "file:notes.txt"})
        self.assertIsNone(i("copy my photos from desktop to pictures"))              # a file copy between folders, not this
        self.assertEqual(i("copy hello world to the clipboard")["args"], {"text": "hello world"})
        self.assertNotEqual(i("copy the link from edge to the clipboard")["tool"], "clipboard.set")   # was: literal text 'the link from edge'


class OfficeFiles(PMCase):
    """Real .docx/.xlsx files: a value is read out of a document's TEXT and written the document's own way (never raw text
    into the zip), then read back; a binary or a new Office file is refused, so nothing is corrupted."""
    def setUp(self):
        super().setUp()
        self.h = Path(self.home) / "u"
        (self.h / "Documents").mkdir(parents=True)
        from pacman_ai import paths
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.h), "USERPROFILE": str(self.h)}),
                  mock.patch.object(paths, "known_folder", lambda n: self.h / n.capitalize())):
            p.start()
            self.addCleanup(p.stop)
        from pacman_ai.computer import docwriter, xlsxwriter_min
        docwriter.create(str(self.h / "Documents" / "invoice.docx"), "Invoice 9\nOrder number: ORD-88\nTotal: $12.40", "Invoice")
        xlsxwriter_min.write(str(self.h / "Documents" / "budget.xlsx"), {"Spending": [["What", "Cost"], ["tea", "2"]]})
        self.app = self.make_app()
        self.copy = self.app.registry.get("xfer.copy").fn

    def test_word_to_excel_and_back_into_word(self):
        from pacman_ai.computer import officeedit as E
        out = self.copy(source="file:invoice.docx", what="total", dest="file:budget.xlsx")
        self.assertIn("Copied the total '$12.40'", out)
        self.assertIn("Checked:", out)
        self.assertIn("Total | $12.40", E.read_sheet(str(self.h / "Documents" / "budget.xlsx")))   # a real new row, not bytes
        (self.h / "Documents" / "notes.docx").write_bytes((self.h / "Documents" / "invoice.docx").read_bytes())
        out = self.copy(source="file:budget.xlsx", what="tea", dest="file:notes.docx")
        self.assertIn("'2'", out)
        self.assertEqual(E.texts(str(self.h / "Documents" / "notes.docx"))[-1], "2")

    def test_refuses_what_would_be_corrupted(self):
        (self.h / "Documents" / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0binary")
        before = (self.h / "Documents" / "photo.png").read_bytes()
        for dest in ("file:photo.png", "file:report.docx", "file:scan.pdf"):
            with self.assertRaises(RuntimeError) as e:
                self.copy(source="file:invoice.docx", what="total", dest=dest)
            self.assertIn("Nothing was copied", str(e.exception))
        self.assertEqual((self.h / "Documents" / "photo.png").read_bytes(), before)
        self.assertFalse((self.h / "Desktop" / "report.docx").exists())
        with self.assertRaises(RuntimeError):
            self.copy(source="file:photo.png", what="total", dest="file:notes.txt")


class MissionScope(unittest.TestCase):
    def test_file_ends_are_checked_against_the_agents_folders(self):
        import tempfile
        from pacman_ai.core.specialists import Scope, get
        ok_dir = tempfile.mkdtemp()
        sc = Scope(get("windows_operator"), paths=[ok_dir])
        self.assertEqual(sc._path_problem({"source": "window:order page", "dest": f"file:{ok_dir}/a.txt"}), "")
        self.assertIn("outside", sc._path_problem({"source": "window:x", "dest": "file:C:/Windows/evil.txt"}))
        self.assertIn("outside", sc._path_problem({"source": "file:C:/Users/x/secret.txt", "dest": f"file:{ok_dir}/a.txt"}))

    def test_a_new_bare_named_file_is_judged_where_it_will_land(self):
        import tempfile
        from pacman_ai import paths
        from pacman_ai.core.specialists import Scope, get
        desk = Path(tempfile.mkdtemp()) / "Desktop"
        desk.mkdir()
        with mock.patch.object(paths, "user_path", lambda p: Path(str(p).replace("~/Desktop", str(desk)))):
            ok = Scope(get("windows_operator"), paths=[str(desk)])
            self.assertEqual(ok._path_problem({"source": "window:x", "dest": "file:pm-new-orders-xyz.txt"}), "")
            no = Scope(get("windows_operator"), paths=[tempfile.mkdtemp()])
            self.assertIn("outside", no._path_problem({"source": "window:x", "dest": "file:pm-new-orders-xyz.txt"}))

    def test_your_words_naming_a_new_file_grant_its_folder(self):
        import tempfile
        from pacman_ai import paths
        from pacman_ai.core.missionrt import MissionRuntime
        home = Path(tempfile.mkdtemp())
        desk = home / "Desktop"
        desk.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}), \
                mock.patch.object(paths, "user_path", lambda p: Path(str(p).replace("~/Desktop", str(desk)))):
            got = MissionRuntime._named_folders([{"tool": "xfer.copy", "args": {"source": "window:x", "dest": "file:pm-new-orders-xyz.txt"}}])
        self.assertEqual(got, [str(desk.resolve())])


if __name__ == "__main__":
    unittest.main()
