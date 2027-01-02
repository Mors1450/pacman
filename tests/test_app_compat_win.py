"""App compatibility on real Windows: the SAME generic capabilities (find the app's window by process, read its controls
through UI Automation, type into it, set a control's value, answer its save prompt) used against several different
built-in apps - nothing app-specific is coded for any of them. Each app is skipped (saying so) if this Windows doesn't
have it. Facts are read back independently of the action (win32 window text, a fresh UIA read, the process exiting)."""
import ctypes
import os
import shutil
import subprocess
import time
import unittest

WIN = os.name == "nt"


def _exe(*candidates):
    for c in candidates:
        p = os.path.expandvars(c)
        if os.path.isfile(p) or shutil.which(p):
            return p
    return ""


class SameValue(unittest.TestCase):
    def test_trailing_line_breaks_only(self):
        from pacman_ai.winapp.uia_native import same_value
        self.assertTrue(same_value("Pakman\r", "Pakman"))
        self.assertTrue(same_value("a\r\n", "a"))
        self.assertFalse(same_value("Pakman ", "Pakman"))
        self.assertFalse(same_value("Pak", "Pakman"))


@unittest.skipUnless(WIN, "real Windows apps")
class GenericOperator(unittest.TestCase):
    def launch(self, exe, title_part):
        from pacman_ai.winapp import desktop_win as d
        p = subprocess.Popen([exe])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        hwnd, end = 0, time.time() + 30
        while time.time() < end and not hwnd:
            hwnd = next((h for h, t in d._windows() if title_part.lower() in t.lower() and d.window_pid(h) == p.pid), 0)
            time.sleep(0.3)
        if not hwnd:                                                # some apps hand off to another process
            hwnd = next((h for h, t in d._windows() if title_part.lower() in t.lower()), 0)
        self.assertTrue(hwnd, f"{exe}: no window with '{title_part}' appeared")
        from pacman_ai.core.observe import foreground_hwnd
        d.focus_hwnd(hwnd)
        end = time.time() + 5
        while time.time() < end and foreground_hwnd() != hwnd:
            time.sleep(0.2)
        self.assertEqual(foreground_hwnd(), hwnd, f"{exe}: its window never came to the front")
        return p, hwnd

    def controls(self, hwnd):
        from pacman_ai.winapp import uia
        res = uia.elements(hwnd, 300)
        els = res["elements"]
        types = {str(e.get("type")) for e in els}
        print(f"\n  {res['window'].get('title')!r}: {len(els)} controls, types {sorted(types)[:14]}")
        return els, types

    def child_text(self, hwnd, classes):
        u = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def each(h, _):
            buf = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(h, buf, 64)
            if buf.value.upper() in classes:
                n = u.SendMessageW(h, 0x000E, 0, 0)                 # WM_GETTEXTLENGTH
                t = ctypes.create_unicode_buffer(n + 1)
                u.SendMessageW(h, 0x000D, n + 1, t)                 # WM_GETTEXT
                found.append(t.value)
            return True
        u.EnumChildWindows(ctypes.c_void_p(hwnd), each, None)
        return found

    def close_without_saving(self, p, hwnd):
        from pacman_ai.winapp import dialogs
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)       # WM_CLOSE
        dl, end = [], time.time() + 10
        while time.time() < end and not dl and p.poll() is None:
            dl = [x for x in dialogs.blocking(hwnd) if x.get("buttons")]
            time.sleep(0.3)
        if dl:
            dont = next((b for b in dl[0]["buttons"] if "don" in b.lower() or b.lower() == "no"), None)
            self.assertIsNotNone(dont, dialogs.describe(dl))
            out = dialogs.answer(dont, hwnd, dialogs=dl)
            self.assertIn("checked: the dialog closed", out)
            print("  save prompt:", dialogs.describe(dl)[:160], "->", out[:80])
        p.wait(15)

    def test_wordpad_type_read_back_and_save_prompt(self):
        exe = _exe(r"%ProgramFiles%\Windows NT\Accessories\wordpad.exe", "write.exe")
        if not exe:
            self.skipTest("WordPad isn't installed on this Windows")
        from pacman_ai.computer import apps
        p, hwnd = self.launch(exe, "WordPad")
        els, types = self.controls(hwnd)
        self.assertGreater(len(els), 10)
        self.assertTrue(types & {"Document", "Edit"}, types)
        apps.type_text("Pakman WordPad check")
        time.sleep(0.6)
        texts = self.child_text(hwnd, {"RICHEDIT50W", "RICHEDIT20W"})
        self.assertTrue(any("Pakman WordPad check" in t for t in texts), texts)
        self.close_without_saving(p, hwnd)

    def test_paint_controls_are_readable(self):
        exe = _exe(r"%WINDIR%\System32\mspaint.exe")
        if not exe:
            self.skipTest("Paint isn't installed on this Windows")
        p, hwnd = self.launch(exe, "Paint")
        els, types = self.controls(hwnd)
        self.assertGreater(len(els), 10)
        self.assertTrue(types & {"Button", "SplitButton", "TabItem", "MenuItem"}, types)
        p.kill()

    def test_character_map_set_value_read_back(self):
        exe = _exe(r"%WINDIR%\System32\charmap.exe")
        if not exe:
            self.skipTest("Character Map isn't installed on this Windows")
        from pacman_ai.winapp import uia
        p, hwnd = self.launch(exe, "Character Map")
        els, types = self.controls(hwnd)
        edit = [e for e in els if e.get("type") == "Edit"]
        self.assertTrue(edit, types)
        sel = {"type": "Edit"} if len(edit) == 1 else {"type": "Edit", "name": edit[0].get("name")}
        uia.act("set_value", sel, hwnd, value="Pakman")
        again = [e for e in uia.elements(hwnd, 300)["elements"] if e.get("type") == "Edit"]
        from pacman_ai.winapp.uia_native import same_value
        self.assertTrue(any(same_value(e.get("value"), "Pakman") for e in again), again)   # rich edits add a trailing CR
        texts = self.child_text(hwnd, {"EDIT", "RICHEDIT20W", "RICHEDIT50W"})
        self.assertTrue(any(t.rstrip("\r\n") == "Pakman" for t in texts), texts)       # win32 agrees with UIA
        p.kill()
        print("  Character Map: set_value read back by UIA and by win32")
