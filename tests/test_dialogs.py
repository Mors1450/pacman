"""Generic handling of a dialog that blocks an app: read its message and buttons through UI Automation, press one of ITS
buttons by name (with approval), check it closed; never answer password/sign-in dialogs. Fakes for the logic (labelled);
a real Notepad 'save changes?' prompt on Windows."""
import os
import subprocess
import time
import unittest

from base import PMCase

from pacman_ai.core import offline
from pacman_ai.winapp import dialogs as D

DLG = {"window": {"title": "Notepad", "class": "#32770", "pid": 7},
       "elements": [{"type": "Text", "name": "Do you want to save changes to Untitled?"},
                    {"type": "Button", "name": "Save", "enabled": True}, {"type": "Button", "name": "Don't Save", "enabled": True},
                    {"type": "Button", "name": "Cancel", "enabled": True}, {"type": "Button", "name": "Close", "enabled": True}]}


class Logic(unittest.TestCase):
    def test_reads_owned_dialog(self):
        dl = D.blocking(100, owned=lambda h: [{"hwnd": 200}], elements=lambda h, n: DLG)
        self.assertEqual(dl[0]["buttons"], ["Save", "Don't Save", "Cancel"])            # title-bar Close left out
        self.assertIn("Do you want to save changes", D.describe(dl))

    def test_dialog_in_front_itself(self):
        dl = D.blocking(300, owned=lambda h: [], identity=lambda h: {"class": "#32770"}, elements=lambda h, n: DLG)
        self.assertEqual(dl[0]["hwnd"], 300)
        self.assertEqual(D.blocking(300, owned=lambda h: [], identity=lambda h: {"class": "Notepad"}), [])

    def test_answer_presses_one_named_button_and_checks(self):
        dl = [D._read(200, lambda h, n: DLG)]
        pressed, alive = [], [True]

        def act(a, sel, h):
            pressed.append((a, sel, h))
            alive[0] = False
        out = D.answer("don’t save", dialogs=dl, act=act, exists=lambda h: alive[0], proc_name=lambda h: "notepad.exe")
        self.assertEqual(pressed, [("invoke", {"name": "Don't Save", "type": "Button"}, 200)])
        self.assertIn("checked: the dialog closed", out)
        self.assertIn("no single button matching 'delete'", D.answer("delete", dialogs=dl, act=act, proc_name=lambda h: "x.exe"))
        stuck = D.answer("Cancel", dialogs=dl, act=lambda *a: None, exists=lambda h: True, proc_name=lambda h: "x.exe", wait=0.3)
        self.assertIn("still open", stuck)

    def test_never_answers_password_or_sign_in(self):
        pw = {"window": {"title": "Windows Security"}, "elements": [{"type": "Edit", "name": "Password", "password": True},
                                                                     {"type": "Button", "name": "OK", "enabled": True}]}
        dl = [D._read(9, lambda h, n: pw)]
        pressed = []
        self.assertIn("won't answer it", D.answer("OK", dialogs=dl, act=lambda *a: pressed.append(a), proc_name=lambda h: "x.exe"))
        dl2 = [D._read(9, lambda h, n: DLG)]
        self.assertIn("won't answer it", D.answer("Save", dialogs=dl2, act=lambda *a: pressed.append(a), proc_name=lambda h: "consent.exe"))
        self.assertEqual(pressed, [])

    def test_two_dialogs_ask_which(self):
        dl = [D._read(1, lambda h, n: DLG), D._read(2, lambda h, n: DLG)]
        self.assertIn("More than one dialog", D.answer("Save", dialogs=dl, act=lambda *a: None))


class Wiring(PMCase):
    def test_routing_and_risk(self):
        app = self.make_app()
        self.assertEqual(offline.intent("what does the dialog say"), {"tool": "dialog.read", "args": {}})
        self.assertEqual(offline.intent("press don't save in the dialog"), {"tool": "dialog.answer", "args": {"button": "don't save"}})
        self.assertEqual(app.registry.get("dialog.answer").risk, 3)
        self.assertTrue(app.registry.get("dialog.read").untrusted)


@unittest.skipUnless(os.name == "nt", "a real Notepad dialog")
class RealNotepadPrompt(unittest.TestCase):
    def test_save_changes_prompt_read_and_answered(self):
        from pacman_ai.computer import apps
        from pacman_ai.winapp import desktop_win as d
        p = subprocess.Popen(["notepad.exe"])
        try:
            hwnd, end = 0, time.time() + 20
            while time.time() < end and not hwnd:
                hwnd = next((h for h, t in d._windows() if t.endswith("Notepad") and d.window_pid(h) == p.pid), 0)
                time.sleep(0.3)
            self.assertTrue(hwnd, "Notepad never appeared")
            d.focus_hwnd(hwnd)
            apps.type_text("Pakman dialog test")
            time.sleep(0.5)
            import ctypes
            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)               # WM_CLOSE: Notepad asks to save
            dl, end = [], time.time() + 10
            while time.time() < end and not dl:
                dl = [x for x in D.blocking(hwnd) if x.get("buttons")]
                time.sleep(0.3)
            self.assertTrue(dl, "no save prompt found")
            text = D.describe(dl)
            self.assertTrue(any("save" in b.lower() for b in dl[0]["buttons"]), text)
            dont = next(b for b in dl[0]["buttons"] if "don" in b.lower())
            out = D.answer(dont, hwnd, dialogs=dl)
            self.assertIn("checked: the dialog closed", out)
            p.wait(10)                                                          # Notepad really closed without saving
            print(f"\nREAL DIALOG: {text} -> {out}")
        finally:
            if p.poll() is None:
                p.kill()


class InFailures(PMCase):
    """A failed UI action says which dialog is in the way (MOCK uia + dialogs, labelled)."""
    def test_ui_act_failure_names_the_blocking_dialog(self):
        from unittest import mock
        from pacman_ai.winapp import uia
        app = self.make_app()
        t = app.registry.get("ui.act")
        err = uia.UiaError("DISABLED", "the control is disabled", {})
        with mock.patch.object(uia, "act", side_effect=err), \
             mock.patch.object(D, "blocking", return_value=[{"hwnd": 5, "title": "Notepad", "text": ["Save changes?"],
                                                             "buttons": ["Save", "Don't Save"], "password": False}]), \
             mock.patch("pacman_ai.core.observe.observed_element", return_value=None), \
             mock.patch("pacman_ai.core.observe.foreground_hwnd", return_value=11), \
             mock.patch("pacman_ai.winapp.desktop_win.window_pid", side_effect=OSError("no win32 here")):
            with self.assertRaises(RuntimeError) as e:
                t.fn("invoke", name="Save", window="")
        self.assertIn("DISABLED", str(e.exception))
        self.assertIn("A dialog 'Notepad' is open: Save changes?. Buttons: Save, Don't Save", str(e.exception))
        self.assertIn("dialog.answer", str(e.exception))
