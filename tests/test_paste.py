"""Blueprint 110: paste multi-line text safely - through the clipboard in one go, your clipboard put back, the result
checked in the focused field (or honestly reported as unchecked). MOCK clipboard/keys/field for the logic (labelled);
a real Notepad paste on Windows."""
import os
import subprocess
import time
import unittest

from base import PMCase

from pacman_ai.winapp import paste as P

CODE = "def add(a, b):\n    return a + b\n\nprint(add(2, 3))"


class Logic(unittest.TestCase):
    def fake(self, lands=True, readable=True):
        st = {"clip": "your own clipboard", "field": "", "keys": []}

        def press(k):
            st["keys"].append(k)
            if lands:
                st["field"] += st["clip"].replace("\n", "\r\n")          # Windows edit boxes use CRLF
        return st, dict(clip_get=lambda: st["clip"], clip_set=lambda t: st.__setitem__("clip", t), press=press,
                        focused_value=(lambda: st["field"]) if readable else (lambda: None), wait=0.3)

    def test_pasted_checked_and_clipboard_restored(self):
        st, kw = self.fake()
        out = P.paste(CODE, **kw)
        self.assertIn("Pasted 4 line(s) (checked", out)
        self.assertEqual(st["keys"], ["ctrl+v"])
        self.assertEqual(st["clip"], "your own clipboard")
        self.assertIn("    return a + b", st["field"].replace("\r\n", "\n"))   # indentation kept exactly

    def test_unreadable_field_is_not_claimed(self):
        st, kw = self.fake(readable=False)
        self.assertIn("couldn't check it arrived", P.paste("hello", **kw))
        self.assertEqual(st["clip"], "your own clipboard")

    def test_paste_that_didnt_land(self):
        st, kw = self.fake(lands=False)
        self.assertIn("didn't show up", P.paste("hello", **kw))
        self.assertEqual(st["clip"], "your own clipboard")

    def test_privacy_setting_means_the_clipboard_is_never_read(self):
        st, kw = self.fake()
        kw["clip_get"] = lambda: (_ for _ in ()).throw(AssertionError("read the clipboard despite the privacy setting"))
        out = P.paste("hello", keep_clipboard=False, **kw)
        self.assertIn("checked", out)
        self.assertIn("I don't read it", out)

    def test_empty_refused(self):
        with self.assertRaises(ValueError):
            P.paste("")


class ToolPrivacy(PMCase):
    def test_never_policy_and_privacy_mode_mean_no_clipboard_read(self):
        from unittest import mock
        app = self.make_app()
        for key, val in (("privacy.clipboard_read", "never"), ("privacy.mode", True)):
            seen = {}
            app.cfg.set("privacy.clipboard_read", "allow")
            app.cfg.set("privacy.mode", False)
            app.cfg.set(key, val)
            with mock.patch.object(P, "paste", lambda text, **k: seen.update(k) or "ok"), \
                 mock.patch("pacman_ai.core.observe.foreground_hwnd", return_value=0):
                app.registry.get("app.paste").fn("hi")
            self.assertIs(seen.get("keep_clipboard"), False, key)
        app.cfg.set("privacy.mode", False)
        app.cfg.set("privacy.clipboard_read", "allow")
        seen = {}
        with mock.patch.object(P, "paste", lambda text, **k: seen.update(k) or "ok"), \
             mock.patch("pacman_ai.core.observe.foreground_hwnd", return_value=0):
            app.registry.get("app.paste").fn("hi")
        self.assertIs(seen.get("keep_clipboard"), True)


@unittest.skipUnless(os.name == "nt", "a real Notepad")
class RealNotepad(unittest.TestCase):
    def test_multiline_paste_into_notepad(self):
        from pacman_ai.computer import clipboard
        from pacman_ai.core.observe import foreground_hwnd
        from pacman_ai.winapp import desktop_win as d
        clipboard.set("the user's clipboard before")
        p = subprocess.Popen(["notepad.exe"])
        try:
            hwnd, end = 0, time.time() + 20
            while time.time() < end and not hwnd:
                hwnd = next((h for h, t in d._windows() if d.window_pid(h) == p.pid and "Notepad" in t), 0)
                time.sleep(0.3)
            self.assertTrue(hwnd)
            d.focus_hwnd(hwnd)
            end = time.time() + 5
            while time.time() < end and foreground_hwnd() != hwnd:
                time.sleep(0.2)
            out = P.paste(CODE)
            self.assertIn("checked: the text is in the field", out)
            self.assertEqual(clipboard.get(), "the user's clipboard before")
            print(f"\nREAL PASTE: {out}")
        finally:
            p.kill()
