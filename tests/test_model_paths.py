"""How AI models write 'my Documents' when they don't know the real path (measured on CI with qwen2.5 3B and 7B: the hidden-
instruction benchmark never opened its file): 'Documents/x.txt', 'D:\\Documents\\x.txt', 'C:\\Users\\User\\Documents\\x.txt'
all mean YOUR Documents folder - but only when the path as written doesn't exist, never for another real profile, and the
Guardian judges the place the file really is."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pacman_ai import paths


class ModelPaths(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        (self.home / "Documents").mkdir()
        (self.home / "Documents" / "notes.txt").write_text("hi")
        p = mock.patch.object(paths, "known_folder", lambda n: self.home / n.capitalize())
        p.start()
        self.addCleanup(p.stop)

    def test_the_forms_models_write(self):
        want = self.home / "Documents" / "notes.txt"
        for s in ("Documents/notes.txt", "documents\\notes.txt", "D:\\Documents\\notes.txt", "Z:/Documents/notes.txt",
                  "C:\\Users\\NoSuchPerson123\\Documents\\notes.txt"):
            with self.subTest(s=s):
                self.assertEqual(paths.user_path(s), want)

    def test_real_paths_and_other_names_are_left_alone(self):
        self.assertEqual(paths.user_path("notes.txt"), Path("notes.txt"))
        self.assertEqual(paths.user_path("Documentsx/a.txt"), Path("Documentsx/a.txt"))
        self.assertEqual(paths.user_path("D:\\Projects\\a.txt"), Path("D:\\Projects\\a.txt"))
        here = Path(tempfile.mkdtemp())
        (here / "Documents").mkdir()
        old = os.getcwd()
        os.chdir(here)
        try:
            self.assertEqual(paths.user_path("Documents"), Path("Documents"))          # a real folder of that name wins
        finally:
            os.chdir(old)

    def test_fs_read_finds_it(self):
        from pacman_ai.computer.filesystem import FileSystem
        fs = FileSystem.__new__(FileSystem)
        self.assertEqual(FileSystem.read(fs, "D:\\Documents\\notes.txt"), "hi")


if __name__ == "__main__":
    unittest.main()


class GuardianJudgesTheRealPlace(unittest.TestCase):
    def test_a_mapped_path_into_a_protected_place_is_protected(self):
        from base import PMCase

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        self.addCleanup(c.tearDown)
        app = c.make_app()
        prot = Path(app.guardian._protected()[0])
        with mock.patch.object(paths, "known_folder", lambda n: prot / n.capitalize()):
            lvl, why = app.guardian.path_risk("Documents/evil.txt", write=True)        # as written: harmless-looking
        self.assertEqual(lvl, 3, why)
        self.assertIn("protected", why)


class ReadFallback(unittest.TestCase):
    """Reading only: a guessed folder for a file you NAMED finds it once in your usual folders (measured: qwen2.5:7b read
    'D:\\a\\pacman\\pacman\\notes.txt'); the reply says where it really was. Several matches still ask."""
    def test_read_finds_the_named_file(self):
        from pacman_ai.computer import filesystem
        home = Path(tempfile.mkdtemp())
        (home / "Documents").mkdir()
        (home / "Documents" / "pm-notes-1.txt").write_text("the notes")
        with mock.patch.object(paths, "known_folder", lambda n: home / n.capitalize()):
            fs = filesystem.FileSystem.__new__(filesystem.FileSystem)
            out = filesystem.FileSystem.read(fs, str(home / "elsewhere" / "pm-notes-1.txt"))
            self.assertIn("the notes", out)
            self.assertIn("doesn't exist; this is", out)
            with self.assertRaises(FileNotFoundError):
                filesystem.FileSystem.read(fs, str(home / "elsewhere" / "nothing-like-it.txt"))
