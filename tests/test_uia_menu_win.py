"""Menus and the dialogs they open, through real Windows UI Automation (blueprint 107; CI-Windows evidence, skipped elsewhere).

A WinForms window with a real MenuStrip (File > New note, File > Recent > Report.txt, a disabled item, and an item that opens a
message box), plus classic Notepad's Win32 menu bar (Help > About Notepad) when Notepad is installed. Every result is read
back from Windows: the label's text, the dialog window appearing and closing, and no menu left open after a failure.
The pure helpers are tested everywhere."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest

from base import AlwaysYes, PMCase
from pacman_ai.core import offline

WIN = os.name == "nt"

APP = r"""
param([string]$Title)
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object System.Windows.Forms.Form
$f.Text = $Title; $f.Width = 480; $f.Height = 260; $f.StartPosition = 'Manual'; $f.Left = 90; $f.Top = 90
$label = New-Object System.Windows.Forms.Label; $label.Name = 'pmLabel'; $label.Text = 'start'; $label.Left = 10; $label.Top = 60; $label.Width = 200
$menu = New-Object System.Windows.Forms.MenuStrip
$file = New-Object System.Windows.Forms.ToolStripMenuItem('&File')
$new = New-Object System.Windows.Forms.ToolStripMenuItem('New note'); $new.Add_Click({ $label.Text = 'new' })
$recent = New-Object System.Windows.Forms.ToolStripMenuItem('Recent')
$rep = New-Object System.Windows.Forms.ToolStripMenuItem('Report.txt'); $rep.Add_Click({ $label.Text = 'recent' })
[void]$recent.DropDownItems.Add($rep)
$off = New-Object System.Windows.Forms.ToolStripMenuItem('Disabled item'); $off.Enabled = $false
$dlg = New-Object System.Windows.Forms.ToolStripMenuItem('Open dialog...')
$timer = New-Object System.Windows.Forms.Timer; $timer.Interval = 150
$timer.Add_Tick({ $timer.Stop(); [void][System.Windows.Forms.MessageBox]::Show($f, 'Menu dialog body', 'Pakman menu dialog', 'OK') })
$dlg.Add_Click({ $timer.Start() })
[void]$file.DropDownItems.AddRange(@($new, $recent, $off, $dlg))
[void]$menu.Items.Add($file)
$f.MainMenuStrip = $menu
$f.Controls.AddRange(@($label, $menu))
[System.Windows.Forms.Application]::Run($f)
"""


def wait_for(fn, seconds=20.0, step=0.2):
    end = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(step)


class Pure(unittest.TestCase):
    def test_names_and_paths(self):
        from pacman_ai.winapp import uia_native as N, uia as U
        self.assertEqual(N.menu_key("&Save As...\tCtrl+Shift+S"), "save as")
        self.assertEqual(N.menu_key("Save As…"), "save as")
        self.assertNotEqual(N.menu_key("Save"), N.menu_key("Save As"))
        self.assertEqual(U.menu_path("View → Zoom → Zoom in"), ["View", "Zoom", "Zoom in"])
        with self.assertRaises(ValueError):
            U.menu_path(" > ")
        with self.assertRaises(ValueError):
            U.menu_path(" > ".join("abcdefg"))
        self.assertIn("It opened: 'About' (window 7)",
                      U.describe_menu({"path": ["Help", "About"], "how": "invoke", "new_windows": [{"hwnd": 7, "class": "#32770", "title": "About"}]}))
        self.assertIn("A menu is still open", U.describe_menu({"path": ["File", "X"], "how": "invoke", "menus_open": True}))
        self.assertIn("it is open now", U.describe_menu({"path": ["File"], "how": "expand"}))

    def test_routing(self):
        cases = {"click file > save as": "file > save as", "choose View → Zoom → Zoom in": "View → Zoom → Zoom in",
                 "use the menu Help > About Notepad": "Help > About Notepad"}
        for text, path in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"].get("path")), ("ui.menu", path), text)
        r = offline.intent("click File > Print in notepad")
        self.assertEqual(r["args"], {"path": "File > Print", "window": "notepad"})
        self.assertEqual(offline.intent("click save")["tool"], "ui.click")


class Risk(PMCase):
    def test_destructive_last_items_ask(self):
        app = self.make_app()
        risk = app.registry.get("ui.menu").risk
        self.assertEqual(risk({"path": "File > Delete"})[0], 3)
        self.assertEqual(risk({"path": "File > Exit"})[0], 3)
        self.assertEqual(risk({"path": "Edit > Clear history"})[0], 3)
        self.assertEqual(risk({"path": "Delete > Properties"})[0], 2)              # only the item that is pressed counts
        self.assertEqual(risk({"path": "View > Zoom > Zoom in"})[0], 2)


@unittest.skipUnless(WIN, "real Windows UI Automation")
class RealMenus(unittest.TestCase):
    def setUp(self):
        from pacman_ai.winapp import desktop_win, uia
        self.U, self.d = uia, desktop_win
        self.dir = tempfile.mkdtemp(prefix="pakman menu ")
        self.script = os.path.join(self.dir, "menuapp.ps1")
        with open(self.script, "w", encoding="utf-8-sig") as f:
            f.write(APP)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        shutil.rmtree(self.dir, True)

    def start(self):
        title = f"Pakman menu test {os.getpid()}"
        p = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", self.script, "-Title", title])
        self.procs.append(p)
        hwnd = wait_for(lambda: next((h for h, t in self.d._windows() if t == title), 0), 40)
        self.assertTrue(hwnd, "test window never appeared")
        self.assertTrue(wait_for(lambda: any(e.get("aid") == "pmLabel" for e in self.U.elements(hwnd)["elements"]), 20))
        self.d.focus_hwnd(hwnd) if hasattr(self.d, "focus_hwnd") else None
        return int(hwnd), self.d.window_pid(hwnd)

    def label(self, hwnd):
        return next(e["name"] for e in self.U.elements(hwnd)["elements"] if e.get("aid") == "pmLabel")

    def no_menu_open(self, pid, hwnd):
        return wait_for(lambda: [h for h in self.U.top_windows(pid) if h != hwnd] == [], 5)

    def test_menu_items_submenus_and_failures(self):
        hwnd, pid = self.start()
        res = self.U.menu("File > New note", hwnd)
        print("\nREAL MENU (WinForms):", res)
        self.assertEqual(res["path"], ["File", "New note"])
        self.assertTrue(wait_for(lambda: self.label(hwnd) == "new", 5), self.label(hwnd))
        self.assertTrue(self.no_menu_open(pid, hwnd))
        self.U.menu("File > Recent > Report.txt", hwnd)
        self.assertTrue(wait_for(lambda: self.label(hwnd) == "recent", 5), self.label(hwnd))
        with self.assertRaises(self.U.UiaError) as e:
            self.U.menu("File > Disabled item", hwnd)
        self.assertEqual(e.exception.code, "DISABLED")
        self.assertTrue(self.no_menu_open(pid, hwnd), self.U.top_windows(pid))           # nothing left hanging open
        with self.assertRaises(self.U.UiaError) as e:
            self.U.menu("File > Missing item", hwnd)
        self.assertEqual(e.exception.code, "NOT_FOUND")
        self.assertIn("New note", e.exception.data.get("available", []))
        self.assertTrue(self.no_menu_open(pid, hwnd), self.U.top_windows(pid))
        self.assertEqual(self.label(hwnd), "recent")                                     # the failures pressed nothing

    def test_menu_opens_a_dialog_that_is_then_closed(self):
        hwnd, pid = self.start()
        res = self.U.menu("File > Open dialog...", hwnd)
        dlg = wait_for(lambda: next((h for h, (_c, t) in self.U.top_windows(pid).items() if t == "Pakman menu dialog"), 0), 10)
        print("\nREAL MENU DIALOG:", res, "dialog window", dlg)
        self.assertTrue(dlg, self.U.top_windows(pid))
        out = self.U.act("invoke", {"name": "OK", "type": "Button"}, dlg)
        self.assertEqual(out["how"], "InvokePattern")
        self.assertTrue(wait_for(lambda: dlg not in self.U.top_windows(pid), 10))

    def test_classic_notepad_menu_bar(self):
        exe = shutil.which("notepad.exe")
        if not exe:
            self.skipTest("Notepad isn't installed")
        p = subprocess.Popen([exe])
        self.procs.append(p)
        hwnd = wait_for(lambda: next((h for h, t in self.d._windows() if t.endswith("Notepad") and self.d.window_pid(h) == p.pid), 0), 30)
        if not hwnd:
            self.skipTest("this Notepad is the packaged app (its window belongs to another process)")
        try:
            res = self.U.menu("Help > About Notepad", hwnd)
        except self.U.UiaError as e:
            self.fail(f"{e.code}: {e} {e.data}")
        about = wait_for(lambda: next((h for h, (_c, t) in self.U.top_windows(p.pid).items() if "About" in t), 0), 10)
        print("\nREAL MENU (Notepad):", res, "about window", about)
        self.assertTrue(about)
        self.U.act("invoke", {"name": "OK", "type": "Button"}, about)
        self.assertTrue(wait_for(lambda: about not in self.U.top_windows(p.pid), 10))


if __name__ == "__main__":
    unittest.main()
