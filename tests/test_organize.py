"""'Organize my Downloads' (owner's vision list). Real files in a temp folder: preview moves nothing; apply sorts by type, skips
downloads in progress / files in use / hidden files, never overwrites, checks every move; undo puts everything back."""
import os
import time
from pathlib import Path

from base import PMCase
from pacman_ai.computer import organize
from pacman_ai.core import offline


class Organize(PMCase):
    def setUp(self):
        super().setUp()
        self.d = Path(self.home) / "dl"
        self.d.mkdir()
        old = time.time() - 3600
        for name in ("report.pdf", "photo.JPG", "setup.exe", "song.mp3", "notes.txt", "weird.xyz", "big.iso.crdownload", ".hidden.pdf"):
            p = self.d / name
            p.write_text(name)
            os.utime(p, (old, old))
        (self.d / "fresh.pdf").write_text("just saved")               # changed seconds ago: may still be in use
        (self.d / "Documents").mkdir()
        (self.d / "Documents" / "report.pdf").write_text("an older report")   # a name clash: must not be overwritten

    def test_preview_moves_nothing(self):
        out = organize.describe(organize.plan(self.d))
        self.assertIn("would move 5 file(s)", out)
        self.assertTrue((self.d / "report.pdf").exists())
        self.assertIn("still downloading", out)

    def test_apply_sorts_checks_and_never_overwrites(self):
        out = organize.apply(self.d)
        self.assertIn("Moved 5 file(s)", out)
        self.assertEqual((self.d / "Documents" / "report.pdf").read_text(), "an older report")
        self.assertEqual((self.d / "Documents" / "report (2).pdf").read_text(), "report.pdf")
        self.assertTrue((self.d / "Images" / "photo.JPG").exists())
        self.assertTrue((self.d / "Installers" / "setup.exe").exists())
        for left in ("weird.xyz", "big.iso.crdownload", ".hidden.pdf", "fresh.pdf"):
            self.assertTrue((self.d / left).exists(), left)

    def test_undo_puts_everything_back(self):
        organize.apply(self.d)
        out = organize.undo()
        self.assertIn("Put 5 file(s) back", out)
        self.assertEqual((self.d / "report.pdf").read_text(), "report.pdf")
        self.assertFalse((self.d / "Images").exists())                   # emptied category folders are removed
        self.assertTrue((self.d / "Documents" / "report.pdf").exists())  # the user's own file stays
        self.assertIn("no organize to undo", organize.undo())

    def test_routes_and_guardian(self):
        self.assertEqual(offline.intent("organize my downloads folder"), {"tool": "files.organize", "args": {"folder": "downloads"}})
        self.assertEqual(offline.intent("undo the organize")["tool"], "files.organize_undo")
        self.assertEqual(offline.intent("clean up my downloads")["tool"], "cleanup.run")
        app = self.make_app()
        t = app.registry.get("files.organize")
        self.assertEqual(t.risk({})[0], 0)
        self.assertGreaterEqual(t.risk({"apply": "true"})[0], 3)          # moving many files asks first


class OrganizeGuardian(PMCase):
    def test_protected_folders_are_refused(self):
        app = self.make_app()
        t = app.registry.get("files.organize")
        protected = "C:\\Windows\\System32" if __import__("os").name == "nt" else "/etc"
        guardian = app.guardian.path_risk(protected, write=True)[0]
        self.assertGreaterEqual(t.risk({"folder": protected, "apply": "true"})[0], max(3, guardian))   # never below the Guardian's rule
        self.assertGreaterEqual(t.risk({"folder": protected})[0], app.guardian.path_risk(protected, write=False)[0])
