"""'Delete / move / rename my latest download', 'where is my resume', 'open my newest download' - on real files in a temporary
home. Was: 'delete my latest download' FORGOT A MEMORY called that. The approval names the exact file; an installer is never
opened at low risk."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import offline


class LatestDownload(PMCase):
    def setUp(self):
        super().setUp()
        self.h = Path(tempfile.mkdtemp())
        for d in ("Documents", "Desktop", "Downloads", "Pictures"):
            (self.h / d).mkdir()
        from pacman_ai import paths
        from pacman_ai.computer import desk
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.h), "USERPROFILE": str(self.h)}),
                  mock.patch.object(paths, "known_folder", lambda n: self.h / n.capitalize()),
                  mock.patch.object(desk, "folder_path", lambda n: self.h / n.capitalize())):
            p.start()
            self.addCleanup(p.stop)
        self.app = self.make_app()
        old = self.h / "Downloads" / "old.pdf"
        old.write_text("old")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        self.new = self.h / "Downloads" / "statement 12.pdf"
        self.new.write_text("new")

    def tool(self, name):
        return self.app.registry.get(name)

    def test_phrases(self):
        self.assertEqual(offline.intent("delete my latest download"), {"tool": "files.latest_act", "args": {"action": "delete"}})
        self.assertEqual(offline.intent("forget my job")["tool"], "memory.forget_about")       # 'forget' is still memory
        self.assertEqual(offline.intent("where is my resume")["args"], {"name": "resume"})
        self.assertEqual(offline.intent("where is the settings button")["tool"], "screen.where")

    def test_rename_then_move_then_delete_the_newest(self):
        lvl, why = self.tool("files.latest_act").risk({"action": "rename", "to": "invoice"})
        self.assertGreaterEqual(lvl, 2)
        self.assertIn("statement 12.pdf", why)                                   # the approval names the exact file
        self.tool("files.latest_act").fn(action="rename", to="invoice")
        self.assertTrue((self.h / "Downloads" / "invoice.pdf").is_file())         # keeps .pdf
        self.tool("files.latest_act").fn(action="move", to="documents")
        self.assertTrue((self.h / "Documents" / "invoice.pdf").is_file())
        self.assertFalse((self.h / "Downloads" / "invoice.pdf").exists())
        self.tool("files.latest_act").fn(action="delete")                        # now old.pdf is the newest download
        self.assertFalse((self.h / "Downloads" / "old.pdf").exists())
        self.assertTrue((self.h / "Documents" / "invoice.pdf").is_file())

    def test_opening_the_newest_installer_asks(self):
        (self.h / "Downloads" / "setup.exe").write_bytes(b"MZ")
        lvl, why = self.tool("files.newest").risk({"kind": "file", "folder": "downloads", "open": True})
        self.assertEqual(lvl, 3)
        self.assertIn("RUNS a program", why)

    def test_newest_of_nothing_is_an_answer_but_opening_it_fails(self):
        empty = self.h / "Empty"
        empty.mkdir()
        out = self.tool("files.newest").fn(kind="text file", folder=str(empty))
        self.assertTrue(out.startswith("Nothing yet:"), out)
        self.assertIn("Empty", out)
        with self.assertRaises(FileNotFoundError):                              # asked to open it: nothing opened = failure
            self.tool("files.newest").fn(kind="text file", folder=str(empty), open=True)

    def test_where(self):
        (self.h / "Documents" / "Resume 2026.docx").write_text("x")
        with mock.patch("pacman_ai.computer.fileops.reveal", lambda p, **k: "Explorer is showing it."):
            out = self.tool("files.where").fn(name="resume")
        self.assertIn("Resume 2026.docx", out)
        (self.h / "Desktop" / "resume old.pdf").write_text("x")
        self.assertIn("2 files are named like 'resume'", self.tool("files.where").fn(name="resume"))


if __name__ == "__main__":
    unittest.main()
