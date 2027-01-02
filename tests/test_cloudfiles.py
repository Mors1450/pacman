"""OneDrive Files On-Demand: placeholders are scanned (they are not links), online-only files are never read by a bulk scan.
Unit tests: the Windows stat fields are faked (SimpleNamespace); on folders, files of one marker size stand in for
online-only files (MOCK of cloudfiles.online_only). The real attribute bits are Windows' documented values."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from base import PMCase
from pacman_ai.winapp import cloudfiles as C

REG = stat.S_IFREG | 0o644
CLOUD = 0x9000001A


class Bits(unittest.TestCase):
    def test_placeholder_is_not_a_link(self):
        for tag in (CLOUD, 0x9000101A, 0x9000F01A):                    # IO_REPARSE_TAG_CLOUD and its variants
            st = NS(st_mode=REG, st_file_attributes=0x400, st_reparse_tag=tag)
            self.assertTrue(C.is_cloud_placeholder(st))
            self.assertFalse(C.is_link(st))

    def test_real_links_still_are(self):
        self.assertTrue(C.is_link(NS(st_mode=REG, st_file_attributes=0x400, st_reparse_tag=0xA0000003)))   # junction
        self.assertTrue(C.is_link(NS(st_mode=REG, st_file_attributes=0x400, st_reparse_tag=0xA000000C)))   # symlink
        self.assertTrue(C.is_link(NS(st_mode=stat.S_IFLNK | 0o777, st_file_attributes=0, st_reparse_tag=0)))
        self.assertTrue(C.is_link(NS(st_mode=REG, st_file_attributes=0x400)))                              # tag unknown
        self.assertFalse(C.is_link(NS(st_mode=REG, st_file_attributes=0x20, st_reparse_tag=0)))

    def test_online_only(self):
        self.assertTrue(C.online_only(NS(st_mode=REG, st_file_attributes=0x400 | 0x400000)))   # RECALL_ON_DATA_ACCESS
        self.assertTrue(C.online_only(NS(st_mode=REG, st_file_attributes=0x40000)))            # RECALL_ON_OPEN
        self.assertTrue(C.online_only(NS(st_mode=REG, st_file_attributes=0x1000)))             # OFFLINE
        self.assertFalse(C.online_only(NS(st_mode=REG, st_file_attributes=0x400)))             # downloaded placeholder
        self.assertFalse(C.online_only(NS(st_mode=REG)))                                       # no Windows fields

    def test_unreadable_path(self):
        self.assertTrue(C.is_link("/no/such/path/x"))
        self.assertFalse(C.online_only("/no/such/path/x"))


MARK = 777_777                                                          # files of this size stand in for online-only ones


def fake_online(x):
    st = x if hasattr(x, "st_size") else os.stat(x)
    return st.st_size == MARK


class Scans(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "a.bin").write_bytes(b"x" * 300_000)
        (self.root / "b.bin").write_bytes(b"x" * 300_000)
        (self.root / "cloud1.bin").write_bytes(b"y" * MARK)
        (self.root / "cloud2.bin").write_bytes(b"y" * MARK)          # identical: would be a duplicate if it were read
        (self.root / "note.txt").write_text("the word invoice is here")
        (self.root / "cloudnote.txt").write_text("invoice " + "z" * (MARK - 8))
        p = mock.patch.object(C, "online_only", fake_online)
        p.start()
        self.addCleanup(p.stop)

    def test_duplicates_never_read_online_only_files(self):
        from pacman_ai.winapp import storage_win as SW
        read = []
        real = SW._hash
        with mock.patch.object(SW, "_hash", lambda path, limit=None: read.append(path) or real(path, limit)):
            out = SW.Storage(api=mock.Mock()).duplicates_report(str(self.root), min_mb=0.1)
        self.assertFalse([p for p in read if "cloud" in p])
        self.assertIn("a.bin", out)
        self.assertNotIn("cloud1.bin", out)
        self.assertIn("3 online-only OneDrive file(s)", out)

    def test_largest_counts_them_apart(self):
        from pacman_ai.winapp import storage_win as SW
        out = SW.Storage(api=mock.Mock()).largest_report(str(self.root), 10)
        self.assertNotIn("cloud1.bin", out)
        self.assertIn("use no space on this PC", out)

    def test_content_search_skips_them(self):
        from pacman_ai.computer.filesystem import FileSystem
        out = FileSystem.__new__(FileSystem).search(str(self.root), text="invoice")
        self.assertIn("note.txt", out)
        self.assertNotIn("cloudnote.txt", out)
        self.assertIn("not searched inside", out)

    def test_name_search_still_lists_them(self):
        from pacman_ai.computer.filesystem import FileSystem
        self.assertIn("cloud1.bin", FileSystem.__new__(FileSystem).search(str(self.root), name="cloud"))

    def test_recycling_a_onedrive_file_is_refused_with_the_reason(self):
        from pacman_ai.winapp import storage_win as SW
        f = self.root / "a.bin"
        real_lstat = os.lstat
        fake = lambda p: NS(st_mode=REG, st_file_attributes=0x400, st_reparse_tag=CLOUD) if Path(p) == f else real_lstat(p)
        with mock.patch.object(SW.os, "lstat", fake):
            with self.assertRaisesRegex(ValueError, "synced by OneDrive"):
                SW.check_recyclable(str(f), home=self.root.parent, protected=[])


class Index(PMCase):
    def test_index_leaves_out_online_only_files(self):
        from pacman_ai.db import Database
        from pacman_ai.intel.fileindex import FileIndex
        root = Path(self.home) / "docs"
        root.mkdir()
        (root / "note.txt").write_text("alpha beta")
        (root / "cloud.txt").write_text("q" * MARK)
        with mock.patch.object(C, "online_only", fake_online):
            s = FileIndex(Database(), {}).index_folder(root)
        self.assertEqual((s["added"], s["online_only"]), (1, 1))

    def test_knowledge_folder_scan_skips_them(self):
        from pacman_ai.core.knowledge import KnowledgeBase as Knowledge
        root = Path(self.home) / "kb"
        root.mkdir()
        (root / "a.md").write_text("hello")
        (root / "cloud.md").write_text("q" * MARK)
        with mock.patch.object(C, "online_only", fake_online):
            names = [p.name for p in Knowledge._walk(root)]
        self.assertEqual(names, ["a.md"])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(os.name == "nt", "real Windows file attributes")
class RealWindowsAttributes(unittest.TestCase):
    """CI-Windows: real attribute bits and reparse tags read from real files (no OneDrive on the runner, so OFFLINE - which
    Windows lets any program set - stands in for an online-only file; a real junction checks the reparse-tag reading)."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def _offline(self, p: Path):
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
        self.assertTrue(ctypes.windll.kernel32.SetFileAttributesW(str(p), attrs | 0x1000))
        self.addCleanup(lambda: ctypes.windll.kernel32.SetFileAttributesW(str(p), attrs))

    def test_offline_file_is_online_only_and_never_hashed(self):
        from pacman_ai.winapp import storage_win as SW
        a, b = self.root / "a.bin", self.root / "b.bin"
        a.write_bytes(b"x" * 200_000)
        b.write_bytes(b"x" * 200_000)
        self._offline(b)
        self.assertTrue(C.online_only(b))
        self.assertFalse(C.online_only(a))
        online = {}
        groups, _ = SW.duplicates(str(self.root), min_bytes=1000, online=online)
        self.assertEqual(groups, [])                                  # b was never read, so no duplicate pair
        self.assertEqual(online.get("files"), 1)

    def test_junction_is_still_a_link(self):
        import subprocess
        target = self.root / "target"
        target.mkdir()
        link = self.root / "jn"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        self.addCleanup(lambda: os.rmdir(link))
        st = os.lstat(link)
        self.assertEqual(getattr(st, "st_reparse_tag", None), 0xA0000003)
        self.assertTrue(C.is_link(link))
        with os.scandir(self.root) as it:
            entry = next(e for e in it if e.name == "jn")
        self.assertTrue(C.is_link(entry))                             # the cached DirEntry stat carries the tag too


class FolderSizeSaysWhatIsOnline(PMCase):
    def test_folder_size_notes_online_only_bytes(self):
        from pacman_ai.computer import fileops
        root = Path(self.home) / "od"
        root.mkdir()
        (root / "local.bin").write_bytes(b"x" * 1000)
        (root / "cloud.bin").write_bytes(b"y" * MARK)
        with mock.patch.object(C, "online_only", fake_online):
            out = fileops.folder_size(str(root))
        self.assertIn("2 file(s)", out)
        self.assertIn("online-only in OneDrive", out)
