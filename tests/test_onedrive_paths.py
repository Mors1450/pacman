"""On many Windows 11 PCs Documents and Desktop live in OneDrive. doc.create, files.zip, charts, image tools and project
setup used plain expanduser, so '~/Documents/report.docx' went to C:\\Users\\me\\Documents - a folder you don't see - while
fs.write went to the real one. Every file tool now uses the same mapping. Real files in a temp folder; known_folder patched."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pacman_ai import paths


class OneDriveFolders(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.docs, self.desk = self.root / "OneDrive" / "Documents", self.root / "OneDrive" / "Desktop"
        self.docs.mkdir(parents=True)
        self.desk.mkdir(parents=True)
        where = {"documents": self.docs, "desktop": self.desk}
        p = mock.patch.object(paths, "known_folder", lambda n: where.get(n.lower(), self.root / n))
        p.start()
        self.addCleanup(p.stop)

    def test_doc_create_goes_to_the_real_documents(self):
        from pacman_ai import tools
        app = mock.Mock()
        out = tools._doc_create(app, "~/Documents/report-od.docx", "# Hi\nbody", "")
        made = self.docs / "report-od.docx"
        self.assertTrue(made.is_file(), out)
        self.assertTrue(zipfile.is_zipfile(made))
        from pacman_ai.core.verifyact import Verifier
        self.assertEqual(Verifier().check("doc.create", {"path": "~/Documents/report-od.docx"}, "")[0], True)

    def test_zip_of_a_desktop_folder(self):
        from pacman_ai.computer import zipper
        (self.desk / "trip").mkdir()
        (self.desk / "trip" / "a.txt").write_text("a")
        z, _msg = zipper.make_zip("~/Desktop/trip")
        self.assertEqual(Path(z).parent.resolve(), self.desk.resolve())
        self.assertEqual(zipfile.ZipFile(z).namelist(), ["trip/a.txt"])

    def test_vision_finds_a_desktop_picture(self):
        from pacman_ai.intel.vision import Vision
        (self.desk / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        seen = []
        router = mock.Mock()
        router.complete = lambda msgs, system, **k: seen.append(k["images"]) or mock.Mock(backend="offline", text="")
        try:
            Vision(router).describe("~/Desktop/pic.png")
        except Exception:  # noqa: BLE001 - only where it looked matters here
            pass
        self.assertEqual([Path(p).resolve() for p in seen[0]], [(self.desk / "pic.png").resolve()])

    def test_expand_is_the_shared_mapping(self):
        self.assertEqual(paths.expand(""), "")
        self.assertEqual(paths.expand(None), "")
        self.assertEqual(Path(paths.expand("~/Documents/proj")), self.docs / "proj")
        self.assertEqual(paths.expand("~/.gitconfig"), str(Path.home() / ".gitconfig"))   # not a known folder: plain expanduser

    def test_disk_usage_and_a_project_folder_in_onedrive(self):
        from pacman_ai.computer import diskusage
        from pacman_ai.dev import scanner
        proj = self.docs / "proj"
        proj.mkdir()
        (proj / "main.py").write_text("print('hi')\n")
        self.assertEqual(Path(scanner.facts("~/Documents/proj")["root"]).resolve(), proj.resolve())
        self.assertGreaterEqual(scanner.facts("~/Documents/proj").get("files", 1), 1)
        self.assertIn("proj", diskusage.top("~/Documents", seconds=5))


if __name__ == "__main__":
    unittest.main()


from base import PMCase  # noqa: E402


class MemoryExportGoesToTheRealDownloads(PMCase):
    def test_export(self):
        dl = Path(self.home) / "Elsewhere" / "Downloads"
        dl.mkdir(parents=True)
        app = self.make_app()
        with mock.patch.object(paths, "known_folder", lambda n: dl if n.lower() == "downloads" else Path(self.home) / n):
            out, _n = app.memory.export()
        self.assertEqual(Path(out).parent, dl)
