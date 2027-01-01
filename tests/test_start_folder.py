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


class MiniBarPlacement(unittest.TestCase):
    """Pure placement maths (unit). The real Edge window position on a scaled / multi-monitor PC is Unproven on the user's PC."""

    def test_100_percent_single_monitor(self):
        self.assertEqual(launcher.mini_position((0, 0, 1920, 1040), 96, 680, 150), "620,874")

    def test_150_percent_scaling_stays_on_screen(self):
        # a 2880x1800 laptop panel at 150% is 1920x1200 in Edge's units; the raw numbers would have put it at x=1100, y=1634
        pos = launcher.mini_position((0, 0, 2880, 1728), 144, 680, 150)
        x, y = map(int, pos.split(","))
        self.assertEqual((x, y), (620, 986))
        self.assertLessEqual(x + 680, 1920)
        self.assertLessEqual(y + 150, 1152)

    def test_tiny_screen_clamps(self):
        self.assertEqual(launcher.mini_position((0, 0, 600, 300), 96, 680, 150), "0,134")

    @unittest.skipUnless(os.name == "nt", "real Windows work area")
    def test_real_work_area(self):
        (l, t, r, b), dpi = launcher.primary_work_area()
        self.assertGreater(r - l, 200)
        self.assertGreater(b - t, 200)
        self.assertGreaterEqual(dpi, 96)


class DpiAwareAtStart(unittest.TestCase):
    def test_startup_makes_the_process_dpi_aware_before_the_runtime(self):
        seen = []

        class Stop:
            def __init__(self, *a, **k):
                seen.append("runtime")
                raise SystemExit(0)
        with mock.patch.object(launcher, "start_in_documents", lambda: None), \
                mock.patch.object(launcher, "dpi_aware", lambda: seen.append("dpi")), \
                mock.patch.object(launcher, "Runtime", Stop):
            with self.assertRaises(SystemExit):
                launcher.main([])
        self.assertEqual(seen, ["dpi", "runtime"])

    def test_uia_scripts_make_powershell_dpi_aware_first(self):
        from pacman_ai.winapp import uia
        for script in (uia.SCRIPT, uia.DUMP):
            self.assertLess(script.index("SetProcessDPIAware()"), script.index("FromHandle"))

    @unittest.skipUnless(os.name == "nt", "real Windows")
    def test_real_process_is_dpi_aware(self):
        import ctypes
        self.assertTrue(launcher.dpi_aware())
        self.assertTrue(ctypes.windll.user32.IsProcessDPIAware())
