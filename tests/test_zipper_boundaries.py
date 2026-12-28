"""Regression tests for archive extraction boundaries that must hold on Windows and POSIX."""
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from pacman_ai.computer import zipper


class ZipExtractionBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="pakman-zip-boundary-"))

    def _archive(self, name, entries):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as archive:
            for info, data in entries:
                archive.writestr(info, data)
        return path

    def test_windows_backslash_parent_traversal_is_rejected_before_extraction(self):
        archive = self._archive("backslash-slip.zip", [
            (r"..\\escaped.txt", "must not escape"),
        ])
        with self.assertRaisesRegex(ValueError, "outside the folder"):
            zipper.unzip_path(str(archive))
        self.assertFalse((self.root.parent / "escaped.txt").exists())
        self.assertFalse((self.root / "backslash-slip").exists())

    def test_symlink_member_is_rejected_before_extraction(self):
        link = zipfile.ZipInfo("link-out")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive = self._archive("symlink.zip", [(link, "../outside.txt")])
        with self.assertRaisesRegex(ValueError, "contains a link"):
            zipper.unzip_path(str(archive))
        self.assertFalse((self.root / "symlink").exists())

    def test_nested_regular_files_still_extract(self):
        archive = self._archive("normal.zip", [
            ("folder/one.txt", "one"),
            ("folder/two.txt", "two"),
        ])
        result = zipper.unzip_path(str(archive))
        self.assertIn("checked: every file is there", result)
        self.assertEqual((self.root / "normal" / "folder" / "one.txt").read_text(), "one")
        self.assertEqual((self.root / "normal" / "folder" / "two.txt").read_text(), "two")


if __name__ == "__main__":
    unittest.main()
