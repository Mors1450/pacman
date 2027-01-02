"""'Move all PDFs from Downloads to Documents' (computer/organize.move_kind, files.move_kind): only that kind, top level,
never overwrites, every move checked, undoable; the approval states how many. Real files in a temp home."""
import os
import time
from pathlib import Path
from unittest import mock

from base import PMCase

from pacman_ai.computer import organize as O
from pacman_ai.core import offline


class MoveKind(PMCase):
    def setUp(self):
        super().setUp()
        self.home = Path(self.home) / "userhome"
        self.dl, self.docs = self.home / "Downloads", self.home / "Documents"
        for d in (self.dl, self.docs, self.dl / "sub"):
            d.mkdir(parents=True, exist_ok=True)
        old = time.time() - 3600
        for n in ("a.pdf", "b.PDF", "c.docx", "sub/d.pdf", ".hidden.pdf"):
            (self.dl / n).write_text(n)
            os.utime(self.dl / n, (old, old))
        (self.docs / "a.pdf").write_text("already here")
        (self.dl / "fresh.pdf").write_text("downloading")                    # changed just now: left alone
        from pacman_ai import paths
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}),
                  mock.patch.object(paths, "known_folder", lambda name: self.home / name.capitalize())):
            p.start()
            self.addCleanup(p.stop)

    def test_moves_only_that_kind_checked_and_undoable(self):
        out = O.move_kind("pdfs", self.dl, self.docs)
        self.assertIn("Moved 2 pdfs", out)
        self.assertEqual(sorted(x.name for x in self.docs.iterdir()), ["a (2).pdf", "a.pdf", "b.PDF"])
        self.assertEqual((self.docs / "a.pdf").read_text(), "already here")            # never overwritten
        self.assertTrue((self.dl / "c.docx").exists() and (self.dl / "sub" / "d.pdf").exists() and (self.dl / "fresh.pdf").exists())
        self.assertIn("Left alone", out)
        O.undo()
        self.assertTrue((self.dl / "a.pdf").exists() and (self.dl / "b.PDF").exists())
        self.assertEqual(sorted(x.name for x in self.docs.iterdir()), ["a.pdf"])

    def test_tool_and_approval_text(self):
        app = self.make_app()
        tool = app.registry.get("files.move_kind")
        level, why = tool.risk({"kind": "pdfs", "from": "downloads", "to": "documents"})
        self.assertGreaterEqual(level, 3)
        self.assertIn("move 2 pdfs", why)
        self.assertIn("Moved 2", tool.fn(kind="pdfs", to="documents", **{"from": "downloads"}))

    def test_phrases_and_kinds(self):
        self.assertEqual(offline.intent("move all pdfs from downloads to documents"),
                         {"tool": "files.move_kind", "args": {"kind": "pdfs", "from": "downloads", "to": "documents"}})
        self.assertIsNone(offline.intent("move the report from downloads to documents"))   # not a kind of file: no bulk move
        self.assertEqual(O.kind_exts("mp3s"), (".mp3",))
        self.assertEqual(O.kind_exts(".docx files"), (".docx",))
        with self.assertRaises(ValueError):
            O.kind_exts("stuff")
        with self.assertRaises(ValueError):
            O.plan_kind("pdfs", self.dl, self.dl)


class MorePhrases(PMCase):
    def test_routes(self):
        i = offline.intent
        for q, want in (("reopen the closed tab", ("app.key", {"combo": "ctrl+shift+t"})),
                        ("bookmark this page", ("app.key", {"combo": "ctrl+d"})),
                        ("go full screen", ("window.arrange", {"action": "fullscreen"})),
                        ("exit full screen", ("window.arrange", {"action": "restore"})),      # never a toggle that could enter it
                        ("what's the battery at", ("battery.check", {})),
                        ("how long has my pc been on", ("system.info", {})),
                        ("how much space is left on c", ("storage.drives", {}))):
            got = i(q)
            self.assertEqual((got["tool"], got["args"]), want, q)


class Folders(PMCase):
    def test_new_folder_gets_a_free_name_and_existing_is_said(self):
        import tempfile
        from pacman_ai.computer.filesystem import FileSystem
        from pacman_ai.core.verifyact import Verifier
        d = Path(tempfile.mkdtemp())
        fs = FileSystem.__new__(FileSystem)
        out1 = fs.mkdir(str(d / "New folder"), unique=True)
        out2 = fs.mkdir(str(d / "New folder"), unique=True)
        self.assertTrue((d / "New folder").is_dir() and (d / "New folder (2)").is_dir())
        self.assertIn("New folder (2)", out2)
        self.assertIn("already exists", fs.mkdir(str(d / "New folder")))
        ok, why = Verifier().check("fs.mkdir", {"path": str(d / "New folder")}, out2)
        self.assertTrue(ok)
        self.assertIn("New folder (2)", why)
        self.assertEqual(offline.intent("make a new folder on the desktop")["args"], {"path": "~/Desktop/New folder", "unique": True})
        self.assertEqual(offline.intent("rename the folder photos to pictures"),
                         {"tool": "fs.rename", "args": {"path": "photos", "new_name": "pictures"}})
