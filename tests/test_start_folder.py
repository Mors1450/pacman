"""The installed app works in YOUR Documents, not the folder Windows started it in (install folder or System32), so a file
named without a folder lands where you (and Pakman's file search) will find it. Unit test with a temp Documents folder."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pacman_ai import paths
from pacman_ai.winapp import launcher


class StartInDocuments(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.addCleanup(os.chdir, self.old)
        self.docs = Path(tempfile.mkdtemp()) / "Documents"
        self.docs.mkdir()

    def test_packaged_app_moves_to_documents(self):
        with mock.patch.object(paths, "known_folder", lambda n: self.docs):
            self.assertEqual(launcher.start_in_documents(frozen=True), str(self.docs))
        self.assertEqual(Path.cwd().resolve(), self.docs.resolve())
        from pacman_ai.computer.filesystem import resolve
        self.assertEqual(resolve("shopping.txt").parent, self.docs.resolve())   # a bare file name goes to Documents

    def test_dev_run_keeps_its_folder(self):
        with mock.patch.object(paths, "known_folder", lambda n: self.docs):
            self.assertIsNone(launcher.start_in_documents(frozen=False))
        self.assertEqual(os.getcwd(), self.old)

    def test_missing_documents_falls_back_to_home(self):
        with mock.patch.object(paths, "known_folder", lambda n: self.docs / "nope"):
            self.assertEqual(launcher.start_in_documents(frozen=True), str(Path.home()))

    def test_startup_calls_it_before_the_runtime(self):
        seen = []

        class Stop:
            def __init__(self, *a, **k):
                seen.append(("runtime", os.getcwd()))
                raise SystemExit(0)
        with mock.patch.object(launcher, "start_in_documents", lambda: seen.append(("docs",))), \
                mock.patch.object(launcher, "Runtime", Stop):
            with self.assertRaises(SystemExit):
                launcher.main([])
        self.assertEqual([x[0] for x in seen], ["docs", "runtime"])


if __name__ == "__main__":
    unittest.main()


class InstalledSelfTestChecksIt(unittest.TestCase):
    def test_e2e_requires_the_installed_check_to_pass(self):
        root = Path(__file__).resolve().parents[1]
        name = "works in your Documents folder"
        self.assertIn(f'_run(results, "{name}"', (root / "pacman_ai/winapp/selftest.py").read_text(encoding="utf-8"))
        e2e = (root / "windows/e2e.ps1").read_text(encoding="utf-8")
        self.assertIn(f'$_.name -eq "{name}" -and $_.status -eq "pass"', e2e)    # a skip in the installed exe fails CI
