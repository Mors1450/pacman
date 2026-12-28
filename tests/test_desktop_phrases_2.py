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
        self.assertEqual(i("close spotify"), {"tool": "app.close_all", "args": {"app": "spotify"}})   # by its program, checked (2026-12-27)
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


class KnownFolders(PMCase):
    """'~/Desktop' means the Desktop Windows shows. Off Windows (and when Windows can't say) it is ~/Desktop. On Windows CI the
    real SHGetKnownFolderPath answer is checked against the shell's own idea of the Desktop."""

    def test_user_path_maps_known_folders(self):
        from pacman_ai import paths
        paths._KNOWN_CACHE.clear()
        self.assertEqual(paths.user_path("~/Desktop/school"), paths.known_folder("desktop") / "school")
        self.assertEqual(paths.user_path("~\\documents"), paths.known_folder("documents"))
        self.assertEqual(paths.user_path("~/notes/x.txt"), Path.home() / "notes" / "x.txt")    # not a known folder: unchanged

    def test_windows_answers_with_the_real_desktop(self):
        import os
        import subprocess
        from pacman_ai import paths
        if os.name != "nt":
            self.skipTest("SHGetKnownFolderPath is Windows-only")
        paths._KNOWN_CACHE.clear()
        shell = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                               capture_output=True, text=True, timeout=30).stdout.strip()
        self.assertEqual(os.path.normcase(str(paths.known_folder("desktop"))), os.path.normcase(shell))

    def test_mkdir_phrase_goes_to_the_known_desktop(self):
        import uuid
        from pacman_ai import paths
        app = self.make_app()
        name = "pakman-test-" + uuid.uuid4().hex[:8]                    # a real folder on the real Desktop: unique, removed after
        target = paths.known_folder("desktop") / name
        self.addCleanup(lambda: target.is_dir() and target.rmdir())
        out = app.registry.get("fs.mkdir").fn(path=offline.intent(f"make a new folder called {name} on my desktop")["args"]["path"])
        self.assertTrue(target.is_dir(), out)


class SystemPhrases(PMCase):
    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("run a virus scan")["tool"], "security.scan_files")       # was terminal.run "a virus scan"
        self.assertEqual(i("run notepad")["tool"], "terminal.run")                    # explicit run commands are unchanged
        self.assertEqual(i("turn the volume to 30")["args"], {"action": "set", "level": "30"})
        self.assertEqual(i("what programs start with windows")["tool"], "startup.list")
        self.assertEqual(i("what's my graphics card")["tool"], "hardware.check")
        self.assertEqual(i("what speakers am i using")["tool"], "audio.devices")


class SchoolPhrases(PMCase):
    def test_routes_and_exact_polynomial_derivatives(self):
        from pacman_ai.computer import mathlab
        i = offline.intent
        self.assertEqual(i("start a pomodoro")["tool"], "focus.start")              # was app.open "a pomodoro"
        self.assertEqual(i("start a focus session for 50 minutes")["args"]["minutes"], 50)
        self.assertEqual(i("what's the derivative of x^2"), {"tool": "math.derive", "args": {"expression": "x^2"}})
        self.assertEqual(mathlab._poly_derivative("x^2"), "2x")
        self.assertEqual(mathlab._poly_derivative("3x^3 + 2x - 5"), "9x^2 + 2")
        self.assertEqual(mathlab._poly_derivative("-x^2+x"), "-2x + 1")
        self.assertIsNone(mathlab._poly_derivative("sin(x)"))
        self.assertNotIn("pip", mathlab.derive("sin(x)"))                            # no Linux install advice


class NoLinuxAdvice(PMCase):
    def test_product_code_gives_no_linux_install_commands(self):
        import pathlib
        import re
        root = pathlib.Path(__file__).resolve().parent.parent / "pacman_ai"
        bad = []
        for f in root.rglob("*.py"):
            text = f.read_text(encoding="utf-8", errors="replace")
            for n, line in enumerate(text.splitlines(), 1):
                if re.search(r"break-system-packages|sudo apt|apt list --upgradable|\"ss\", \"-ltn|hostname -I", line):
                    bad.append(f"{f.relative_to(root)}:{n}")
        self.assertEqual(bad, [])


class SecurityPhrases(PMCase):
    def test_routes_to_read_only_checks(self):
        i = offline.intent
        self.assertEqual(i("show me the audit log")["tool"], "audit.tail")                 # was a WEB search
        self.assertEqual(i("what has pakman done today")["tool"], "audit.tail")
        self.assertEqual(i("check my firewall")["tool"], "security.firewall")      # the quick firewall-only check (2026-12-25)
        self.assertEqual(i("is windows defender on")["tool"], "security.scan")
        self.assertEqual(i("has anyone hacked my computer")["tool"], "security.processes")
        self.assertEqual(i("what's connecting to the internet")["tool"], "security.network")


class ScreenshotTo(PMCase):
    def test_save_to_a_known_folder_is_checked(self):
        from unittest import mock
        from pacman_ai import paths
        from pacman_ai.computer import screenshot
        app = self.make_app()
        shot = Path(self.home) / "shot.png"
        shot.write_bytes(b"\x89PNG fake")
        desk_dir = Path(self.home) / "Desk"
        desk_dir.mkdir()
        with mock.patch.object(screenshot, "capture", lambda *a, **k: str(shot)), \
                mock.patch.dict(paths._KNOWN_CACHE, {"desktop": str(desk_dir)}):      # capture is a recorder (no screen in CI)
            out = app.registry.get("screen.capture").fn(save_to="desktop")
        self.assertTrue((desk_dir / "shot.png").is_file(), out)
        self.assertEqual(offline.intent("take a screenshot and save it to my desktop"), {"tool": "screen.capture", "args": {"save_to": "desktop"}})
