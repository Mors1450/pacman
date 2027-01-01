"""Everyday file requests (computer/fileops.py + phrases): open by name, show where it is, folder size, zip contents, copy,
restore from Pakman's trash, newest of a kind, add a line to a text file. Real files in a temp home with the known
folders patched; opening and Explorer use FAKE starters/window lists (labelled) - real Windows is in test_fileops_win.py."""
import os
import time
import zipfile
from pathlib import Path
from unittest import mock

from base import PMCase

from pacman_ai.computer import fileops as F
from pacman_ai.core import offline


class _Home(PMCase):
    def setUp(self):
        super().setUp()
        self.u = Path(self.home) / "userhome"
        for d in ("Desktop", "Documents", "Downloads"):
            (self.u / d).mkdir(parents=True, exist_ok=True)
        from pacman_ai import paths
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.u), "USERPROFILE": str(self.u)}),
                  mock.patch.object(paths, "known_folder", lambda name: self.u / name.capitalize())):
            p.start()
            self.addCleanup(p.stop)
        self.app = self.make_app()


class Files(_Home):
    def test_open_by_bare_name_checks_a_window(self):
        (self.u / "Documents" / "report.pdf").write_bytes(b"%PDF-1.4")
        started = []
        out = F.open_file("report.pdf", start=started.append, windows=lambda: [(1, "report.pdf - Adobe Acrobat")], wait=0.5)
        self.assertEqual(started, [str(self.u / "Documents" / "report.pdf")])
        self.assertIn("on screen in 'report.pdf - Adobe Acrobat'", out)
        out = F.open_file("report.pdf", start=lambda p: None, windows=lambda: [], wait=0.3)
        self.assertIn("don't see a window", out)                              # not claimed when nothing showed up
        (self.u / "Desktop" / "report.pdf").write_bytes(b"x")
        with self.assertRaises(LookupError):
            F.open_file("report.pdf", start=started.append, windows=lambda: [], wait=0.1)   # two: asks, never guesses

    def test_programs_ask_first(self):
        (self.u / "Downloads" / "setup.exe").write_bytes(b"MZ")
        (self.u / "Downloads" / "notes.txt").write_text("x")
        risk = self.app.registry.get("files.open").risk
        self.assertEqual(risk({"path": "setup.exe"})[0], 3)
        self.assertIn("RUNS a program", risk({"path": "setup.exe"})[1])
        self.assertLess(risk({"path": "notes.txt"})[0], 3)

    def test_reveal_size_zip_list_duplicate(self):
        f = self.u / "Documents" / "a.txt"
        f.write_text("hello")
        ran = []
        out = F.reveal("a.txt", run=ran.append, windows=lambda: [(1, "Documents")], wait=0.3)
        self.assertEqual(ran, [["explorer", "/select,", str(f)]])
        self.assertIn("highlighted", out)
        ran.clear()                                                      # a FOLDER is opened, not highlighted in its parent
        out = F.reveal(str(self.u / "Documents"), run=ran.append, windows=lambda: [(1, "Documents")], wait=0.3)
        self.assertEqual(ran, [["explorer", str((self.u / "Documents").resolve())]])   # resolved: Windows short names (RUNNER~1) expand
        self.assertIn("Opened the folder Documents", out)
        (self.u / "Documents" / "big.bin").write_bytes(b"0" * 5000)
        out = F.folder_size("documents")
        self.assertIn("2 file(s)", out)
        self.assertIn("big.bin", out)
        z = self.u / "Downloads" / "r.zip"
        with zipfile.ZipFile(z, "w") as zz:
            zz.writestr("x/y.txt", "abc")
        self.assertIn("x/y.txt", F.zip_list("r.zip"))
        self.assertIn("a - Copy.txt", F.duplicate("a.txt"))
        self.assertIn("a - Copy (2).txt", F.duplicate("a.txt"))
        self.assertEqual((self.u / "Documents" / "a - Copy.txt").read_text(), "hello")

    def test_delete_then_restore_never_overwrites(self):
        f = self.u / "Documents" / "hello.txt"
        f.write_text("one")
        self.app.registry.get("fs.delete").fn(path="hello.txt")
        self.assertFalse(f.exists())
        f.write_text("a new file in its place")
        out = self.app.registry.get("fs.restore").fn(name="hello.txt")
        self.assertIn("hello (restored).txt", out)
        self.assertEqual((self.u / "Documents" / "hello (restored).txt").read_text(), "one")
        self.assertEqual(f.read_text(), "a new file in its place")
        self.assertIn("empty", self.app.registry.get("fs.restore").fn())
        (self.u / "Desktop" / "b.txt").write_text("b")
        self.app.registry.get("fs.delete").fn(path="b.txt")
        self.assertIn("Restored", self.app.registry.get("fs.restore").fn())          # 'undo the delete': the last one
        self.assertTrue((self.u / "Desktop" / "b.txt").exists())

    def test_trash_list(self):
        self.assertIn("empty", self.app.registry.get("fs.trash_list").fn())
        (self.u / "Documents" / "gone.txt").write_text("x")
        self.app.registry.get("fs.delete").fn(path="gone.txt")
        out = self.app.registry.get("fs.trash_list").fn()
        self.assertIn("gone.txt - deleted", out)
        self.assertIn(str(self.u / "Documents"), out)
        self.assertEqual(offline.intent("what did you delete")["tool"], "fs.trash_list")
        self.assertEqual(offline.intent("open the recycle bin")["args"], {"path": "recycle bin"})

    def test_newest_of_a_kind_and_append_a_line(self):
        old, new = self.u / "Documents" / "old.docx", self.u / "Desktop" / "new.docx"
        old.write_text("o")
        new.write_text("n")
        os.utime(old, (time.time() - 999, time.time() - 999))
        (self.u / "Downloads" / "z.pdf").write_text("p")
        self.assertEqual(F.newest("word document"), new)
        self.assertEqual(F.newest("pdf"), self.u / "Downloads" / "z.pdf")
        todo = self.u / "Desktop" / "todo.txt"
        todo.write_text("eggs")                                                  # no line break at the end
        out = self.app.registry.get("fs.append").fn(path="todo.txt", content="buy milk", line=True)
        self.assertIn("checked", out)
        self.assertEqual(todo.read_text(), "eggs\nbuy milk\n")
        with self.assertRaises(FileNotFoundError):
            self.app.registry.get("fs.append").fn(path="nothere.txt", content="x", line=True)   # never a new file in Pakman's folder


class FindKind(_Home):
    def test_lists_that_kind_newest_first(self):
        a, b = self.u / "Documents" / "a.xlsx", self.u / "Downloads" / "sub" / "b.csv"
        b.parent.mkdir()
        a.write_text("a")
        b.write_text("b")
        os.utime(a, (time.time() - 500, time.time() - 500))
        (self.u / "Desktop" / "c.pdf").write_text("c")
        out = F.find_kind("excel files")
        self.assertIn("2 excel files found", out)
        self.assertLess(out.index("b.csv"), out.index("a.xlsx"))
        self.assertNotIn("c.pdf", out)
        self.assertIn("c.pdf", F.find_kind("pdfs", "desktop"))
        self.assertIn("found no", F.find_kind(".psd files"))
        self.assertEqual(offline.intent("find all excel files"), {"tool": "files.find_kind", "args": {"kind": "excel files", "folder": ""}})
        self.assertEqual(offline.intent("show me my photos")["tool"], "app.open_path")       # still opens Pictures, as before
        self.assertEqual(offline.intent("find big files")["tool"], "storage.largest")          # a size question, not a '.big' file type


class Phrases(PMCase):
    def test_routes(self):
        i = offline.intent
        for q, tool, args in (
                ("open report.pdf", "files.open", {"path": "report.pdf"}),
                ("open budget.xlsx", "files.open", {"path": "budget.xlsx"}),
                ("where did you put hello.txt", "files.reveal", {"path": "hello.txt"}),
                ("open the folder where report.pdf is", "files.reveal", {"path": "report.pdf"}),
                ("how big is my downloads folder", "files.size", {"folder": "downloads"}),
                ("what's in report.zip", "files.zip_list", {"path": "report.zip"}),
                ("show me what's in my downloads", "fs.list", {"path": "~/Downloads"}),
                ("make a copy of report.pdf", "fs.duplicate", {"path": "report.pdf"}),
                ("restore hello.txt from the recycle bin", "fs.restore", {"name": "hello.txt"}),
                ("undo the delete", "fs.restore", {}),
                ("open the most recent word document", "files.newest", {"kind": "word document", "folder": "", "open": True}),
                ("add buy milk to todo.txt", "fs.append", {"path": "todo.txt", "content": "buy milk", "line": True}),
                ("sleep the pc", "system.power", {"action": "suspend"})):
            got = i(q)
            self.assertEqual((got["tool"], got["args"]), (tool, args), q)
        self.assertEqual(i("open google.com")["tool"], "browser.open")                # websites still open as websites
        self.assertIsNone(i("how big is the sun"))
