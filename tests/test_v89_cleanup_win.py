import os
import unittest
from pathlib import Path

from base import PMCase
from pacman_ai.computer import diskusage


class Places(PMCase):
    def test_windows_space_hogs(self):
        env = {"LOCALAPPDATA": "C:\\Users\\me\\AppData\\Local", "TEMP": "C:\\Users\\me\\AppData\\Local\\Temp", "WINDIR": "C:\\Windows"}
        labels = {label.split(" (")[0]: str(p) for label, p in diskusage.cleanup_places(env, Path("C:/Users/me"))}
        self.assertIn("your Temp folder", labels)
        self.assertIn("Edge cache", labels)
        self.assertIn("Windows Update downloads", labels)
        self.assertIn("SoftwareDistribution", labels["Windows Update downloads"])
        for label in labels:
            self.assertNotRegex(label, r"apt|Trash|\\.cache|journal")              # nothing Linux

    def test_report_is_read_only_and_never_lists_empty_places(self):
        out = diskusage.cleanup_report()
        self.assertIn("nothing has been deleted", out)
        self.assertNotIn("0 B  ", out)


@unittest.skipUnless(os.name == "nt", "real Recycle Bin query (Unit-Windows evidence)")
class RealWindows(unittest.TestCase):
    def test_recycle_bin_query(self):
        size, items = diskusage.recycle_bin()
        self.assertGreaterEqual(size, 0)
        self.assertGreaterEqual(items, 0)
