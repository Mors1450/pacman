import os
import time
import unittest

from base import PMCase
from pacman_ai.winapp import awareness as A


class Describe(unittest.TestCase):
    def test_apps_and_things(self):
        d = A.describe("● main.py - pacman - Visual Studio Code", "Code.exe")
        self.assertEqual((d["app"], d["kind"]), ("VS Code", "file"))
        self.assertEqual(d["thing"], "main.py in project 'pacman'")
        d = A.describe("Assignments - Google Classroom - Profile 1 - Microsoft​ Edge", "msedge.exe")
        self.assertEqual(d["kind"], "web page")
        self.assertIn("Google Classroom", d["thing"])
        self.assertEqual(A.describe("Downloads", "explorer.exe")["kind"], "folder")
        self.assertEqual(A.describe("*essay.docx - Word", "WINWORD.EXE")["thing"], "essay.docx")
        self.assertEqual(A.describe("Python - Traceback: ZeroDivisionError", "WindowsTerminal.exe")["kind"], "error")

    def test_private_windows_are_never_read(self):
        for title, exe in (("Bank - InPrivate - Microsoft Edge", "msedge.exe"), ("Vault", "1Password.exe"), ("New Incognito tab - Google Chrome", "chrome.exe")):
            d = A.describe(title, exe)
            self.assertTrue(d["private"], title)
            self.assertEqual(d["thing"], "")


class Tracking(unittest.TestCase):
    def test_history_section_and_switch_off(self):
        t = [1000.0]
        on = [True]
        a = A.Awareness(enabled=lambda: on[0], clock=lambda: t[0])
        a.feed("Assignments - Google Classroom - Microsoft Edge", "msedge.exe", 11)
        t[0] += 30
        a.feed("main.py - pacman - Visual Studio Code", "Code.exe", 12)
        a.feed("main.py - pacman - Visual Studio Code", "Code.exe", 12)               # same window again: no duplicate
        t[0] += 180
        s = a.section()
        self.assertIn("Now: VS Code - file: main.py in project 'pacman' (for 3 min)", s)
        self.assertIn("Before: Edge - web page", s)
        self.assertIn("<untrusted_content>", s)                                       # titles can come from websites
        self.assertEqual(len(a.history), 2)
        on[0] = False
        self.assertEqual(a.section(), "")
        a.feed("x", "notepad.exe")
        self.assertEqual(a.history, [])                                               # switching it off forgets

    def test_private_window_in_the_section(self):
        a = A.Awareness()
        a.feed("Bank - InPrivate - Microsoft Edge", "msedge.exe")
        self.assertIn("(private window - not read)", a.section())
        self.assertNotIn("Bank", a.section())


class InTheBrain(PMCase):
    def test_context_includes_the_front_window_but_cloud_does_not(self):
        app = self.make_app()
        a = A.Awareness()
        a.feed("Fractions worksheet - Google Classroom - Microsoft Edge", "msedge.exe")
        app.context.front_window = a.section
        system, _ = app.context.build("what does this question mean", [])
        self.assertIn("FRONT WINDOW", system)
        self.assertIn("Fractions worksheet", system)
        from pacman_ai.core.privacy import for_cloud
        cloud, removed = for_cloud(system, app.context.last_private, app.cfg)
        self.assertNotIn("Fractions worksheet", cloud)                                # stays on the PC unless you allow sharing
        self.assertTrue(removed)

    def test_screen_context_tool_when_off(self):
        from pacman_ai.ext.registry import CallContext
        from base import AlwaysYes
        app = self.make_app()
        app.cfg.set("awareness.enabled", False)
        r = app.registry.call("screen.context", {}, CallContext(AlwaysYes(), "test"))
        self.assertIn("awareness is off", r.output)


@unittest.skipUnless(os.name == "nt", "real WinEvent hook (Unit-Windows evidence)")
class RealHook(unittest.TestCase):
    def test_hook_runs_and_reads_the_front_window(self):
        a = A.Awareness()
        self.assertTrue(a.start(), a.error)
        try:
            cur = a.refresh()
            self.assertIsNotNone(cur)
            self.assertTrue(cur["exe"])
        finally:
            a.stop()
        time.sleep(0.3)
