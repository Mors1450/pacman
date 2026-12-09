import tempfile
import unittest
from pathlib import Path

from pacman_ai.security.trust import is_untrusted_path


class UntrustedPathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pakman-trust-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "profile"
        self.home.mkdir()
        self.downloads = self.home / "Downloads"
        self.downloads.mkdir()
        (self.home / "Documents").mkdir()

    def classify(self, path):
        return is_untrusted_path(path, home=self.home, downloads=self.downloads)

    def test_downloads_are_untrusted_even_inside_profile(self):
        self.assertTrue(self.classify(self.downloads / "installer.exe"))
        self.assertTrue(self.classify(self.downloads / "nested" / "document.pdf"))

    def test_normal_profile_documents_are_not_untrusted(self):
        self.assertFalse(self.classify(self.home / "Documents" / "notes.txt"))

    def test_paths_outside_profile_are_untrusted(self):
        outside = Path(self.temp.name) / "shared" / "input.txt"
        self.assertTrue(self.classify(outside))

    def test_path_traversal_is_resolved_before_trust_decision(self):
        escape = self.home / "Documents" / ".." / ".." / "outside.txt"
        self.assertTrue(self.classify(escape))

    def test_downloads_symlink_location_remains_untrusted(self):
        target = self.home / "Documents" / "linked.txt"
        link = self.downloads / "linked.txt"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is unavailable")
        self.assertTrue(self.classify(link))


if __name__ == "__main__":
    unittest.main()
