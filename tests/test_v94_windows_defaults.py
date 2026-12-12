import os
import unittest
from pathlib import Path

from pacman_ai.config import DEFAULTS


class WindowsDefaultPathTests(unittest.TestCase):
    def test_filesystem_roots_are_windows_user_locations(self):
        import tempfile
        roots = DEFAULTS["security"]["fs_roots"]
        self.assertEqual(roots[0], str(Path.home()))
        tmp = Path(tempfile.gettempdir()).resolve()
        inside = Path.home().resolve() in tmp.parents or tmp == Path.home().resolve()
        self.assertEqual(roots[1:], [] if inside else [tempfile.gettempdir()])   # %TEMP% only when redirected outside the profile

    def test_sensitive_user_files_are_protected_in_appdata(self):
        protected = DEFAULTS["security"]["protected_paths"]
        roaming = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        expected = roaming / "PacMan"
        self.assertIn(str(expected / "vault.enc"), protected)
        self.assertIn(str(expected / "audit.log"), protected)
        self.assertIn(str(expected / "config.json"), protected)

    def test_scan_defaults_use_windows_temp_and_downloads(self):
        scans = DEFAULTS["security"]["scan_paths"]
        local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        temp = Path(os.environ.get("TEMP") or (local / "Temp"))
        self.assertEqual(scans[0], str(temp))
        self.assertEqual(scans[1], str(Path.home() / "Downloads"))
        self.assertNotIn("/dev/shm", scans)


if __name__ == "__main__":
    unittest.main()
