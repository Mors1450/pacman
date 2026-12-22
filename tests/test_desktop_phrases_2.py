"""Everyday desktop requests that misrouted (measured 2026-12-21):
'close all my windows' -> app.close("all my windows"); 'show me my largest files' -> a WEB search; 'show my desktop' -> the Desktop
folder; 'empty the recycle bin' / 'zip my documents folder' not understood. Real parser, registry, Guardian and file system."""
import zipfile
from pathlib import Path

from base import PMCase
from pacman_ai.computer import zipper
from pacman_ai.core import offline


class DesktopPhrases(PMCase):
    def test_routes(self):
        i = offline.intent
        self.assertIsNone(i("close all my windows"))                       # never a fuzzy close on "all my windows"
        self.assertEqual(i("close spotify")["args"], {"title": "spotify"})
        self.assertEqual(i("show my desktop")["tool"], "window.show_desktop")
        self.assertEqual(i("open my desktop folder")["tool"], "app.open_path")
        self.assertEqual(i("show me my largest files"), {"tool": "storage.largest", "args": {"path": "~"}})
        self.assertEqual(i("what are the biggest files in my downloads")["args"], {"path": "~/Downloads"})
        self.assertEqual(i("empty the recycle bin"), {"tool": "cleanup.run", "args": {"categories": "trash", "apply": "true"}})
        self.assertEqual(i("zip my documents folder"), {"tool": "files.zip", "args": {"path": "documents"}})

    def test_emptying_the_recycle_bin_asks_first(self):
        app = self.make_app()
        risk = app.registry.get("cleanup.run").risk({"categories": "trash", "apply": "true"})
        self.assertGreaterEqual(risk[0], 3)                                 # Guardian: 3 = ask you first (permanent delete)


class Zipping(PMCase):
    def setUp(self):
        super().setUp()
        self.d = Path(self.home) / "work" / "notes"
        (self.d / "sub").mkdir(parents=True)
        (self.d / "a.txt").write_text("hello")
        (self.d / "sub" / "b.txt").write_text("world")

    def test_zips_a_folder_next_to_it_and_checks_it(self):
        out = zipper.zip_path(str(self.d))
        z = self.d.parent / "notes.zip"
        self.assertIn("checked", out)
        with zipfile.ZipFile(z) as f:
            self.assertEqual(sorted(f.namelist()), ["notes/a.txt", "notes/sub/b.txt"])
            self.assertEqual(f.read("notes/sub/b.txt"), b"world")

    def test_never_overwrites(self):
        (self.d.parent / "notes.zip").write_text("mine")
        zipper.zip_path(str(self.d))
        self.assertEqual((self.d.parent / "notes.zip").read_text(), "mine")
        self.assertTrue((self.d.parent / "notes (2).zip").exists())

    def test_too_big_is_refused_before_writing(self):
        old = zipper.MAX_BYTES
        zipper.MAX_BYTES = 3
        try:
            with self.assertRaises(ValueError):
                zipper.zip_path(str(self.d))
        finally:
            zipper.MAX_BYTES = old
        self.assertFalse(list(self.d.parent.glob("*.zip*")))

    def test_missing_path(self):
        with self.assertRaises(FileNotFoundError):
            zipper.zip_path(str(self.d / "nope"))
