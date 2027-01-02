"""Observe API + verified UI Automation actions against a REAL Windows test window (CI-Windows evidence; skipped elsewhere).

The test window is a small WinForms app started in its own PowerShell process. WinForms exposes each control's Name as its
UI Automation AutomationId, so the targets are stable ids: pmCount (button that adds 1 to pmLabel), pmCheck (check box),
pmText (text box), pmPw (password box), pmOff (disabled button), pmSame1/pmSame2 (two buttons both named 'Same'),
pmRebuild (re-creates pmCount at another place: the old element becomes stale), pmRemove (removes pmCount).
Every check reads the result back from Windows through UI Automation - nothing is assumed from a return code."""
import os
import subprocess
import tempfile
import time
import unittest

from base import AlwaysYes, PMCase

WIN = os.name == "nt"

APP = r"""
param([string]$Title)
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object System.Windows.Forms.Form
$f.Text = $Title; $f.Width = 520; $f.Height = 320; $f.StartPosition = 'Manual'; $f.Left = 80; $f.Top = 80
function B($name, $text, $x, $y) { $b = New-Object System.Windows.Forms.Button; $b.Name = $name; $b.Text = $text; $b.Left = $x; $b.Top = $y; $b.Width = 90; return $b }
$label = New-Object System.Windows.Forms.Label; $label.Name = 'pmLabel'; $label.Text = '0'; $label.Left = 10; $label.Top = 10; $label.Width = 200
$script:count = B 'pmCount' 'Count' 10 40
$script:count.Add_Click({ $label.Text = [string]([int]$label.Text + 1) })
$off = B 'pmOff' 'Off' 110 40; $off.Enabled = $false
$check = New-Object System.Windows.Forms.CheckBox; $check.Name = 'pmCheck'; $check.Text = 'Option'; $check.Left = 10; $check.Top = 75
$text = New-Object System.Windows.Forms.TextBox; $text.Name = 'pmText'; $text.AccessibleName = 'Full name:'; $text.Left = 10; $text.Top = 105; $text.Width = 220
$pw = New-Object System.Windows.Forms.TextBox; $pw.Name = 'pmPw'; $pw.UseSystemPasswordChar = $true; $pw.Text = 'secret-value'; $pw.Left = 240; $pw.Top = 105
$s1 = B 'pmSame1' 'Same' 10 140; $s1.Add_Click({ $label.Text = 'same1' })
$s2 = B 'pmSame2' 'Same' 110 140; $s2.Add_Click({ $label.Text = 'same2' })
$rebuild = B 'pmRebuild' 'Rebuild' 210 140
$rebuild.Add_Click({
  $f.Controls.Remove($script:count); $script:count.Dispose()
  $n = B 'pmCount' 'Count' 300 200
  $n.Add_Click({ $label.Text = [string]([int]$label.Text + 1) })
  $f.Controls.Add($n); $script:count = $n
})
$remove = B 'pmRemove' 'Remove' 310 140
$remove.Add_Click({ $f.Controls.Remove($script:count); $script:count.Dispose() })
$f.Controls.AddRange(@($label, $script:count, $off, $check, $text, $pw, $s1, $s2, $rebuild, $remove))
[System.Windows.Forms.Application]::Run($f)
"""

# A second window for blueprint 74 (indicators): two tabs (the second selected), a progress bar at 40%, a status bar saying
# 'Ready to sync', and - after 1.5 s - a Yes/No message box owned by the window.
INDICATORS = r"""
param([string]$Title)
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object System.Windows.Forms.Form
$f.Text = $Title; $f.Width = 460; $f.Height = 300; $f.StartPosition = 'Manual'; $f.Left = 120; $f.Top = 120
$tabs = New-Object System.Windows.Forms.TabControl; $tabs.Name = 'pmTabs'; $tabs.Left = 10; $tabs.Top = 10; $tabs.Width = 300; $tabs.Height = 120
$t1 = New-Object System.Windows.Forms.TabPage; $t1.Text = 'General'; $t2 = New-Object System.Windows.Forms.TabPage; $t2.Text = 'Advanced'
$tabs.TabPages.AddRange(@($t1, $t2)); $tabs.SelectedIndex = 1
$bar = New-Object System.Windows.Forms.ProgressBar; $bar.Name = 'pmProgress'; $bar.Left = 10; $bar.Top = 150; $bar.Width = 300; $bar.Minimum = 0; $bar.Maximum = 200; $bar.Value = 80
$strip = New-Object System.Windows.Forms.StatusStrip; $strip.Name = 'pmStatus'
$lbl = New-Object System.Windows.Forms.ToolStripStatusLabel; $lbl.Text = 'Ready to sync'; [void]$strip.Items.Add($lbl)
$f.Controls.AddRange(@($tabs, $bar, $strip))
$timer = New-Object System.Windows.Forms.Timer; $timer.Interval = 1500
$timer.Add_Tick({ $timer.Stop(); [void][System.Windows.Forms.MessageBox]::Show($f, 'Overwrite the old file?', 'Pakman confirm test', 'YesNo') })
$f.Add_Shown({ $timer.Start() })
[System.Windows.Forms.Application]::Run($f)
"""


def wait_for(fn, seconds=20.0, step=0.2):
    end = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(step)


@unittest.skipUnless(WIN, "real Windows UI Automation")
class RealTestWindow(unittest.TestCase):
    def setUp(self):
        from pacman_ai.core import observe as O
        from pacman_ai.winapp import desktop_win, uia
        self.O, self.U, self.d = O, uia, desktop_win
        O._cache.clear()
        self.dir = tempfile.mkdtemp(prefix="pakman uia ")
        self.script = os.path.join(self.dir, "testapp.ps1")
        with open(self.script, "w", encoding="utf-8-sig") as f:
            f.write(APP)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        __import__("shutil").rmtree(self.dir, True)

    def start(self, tag):
        title = f"Pakman UIA test {tag} {os.getpid()}"
        p = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", self.script, "-Title", title])
        self.procs.append(p)
        hwnd = wait_for(lambda: next((h for h, t in self.d._windows() if t == title), 0), 40)
        self.assertTrue(hwnd, f"test window '{title}' never appeared; windows: {[t for _h, t in self.d._windows()][:15]}")
        # the controls are created before Application.Run; wait until UIA sees them
        seen = {}

        def ready():
            seen["r"] = self.U.elements(hwnd)
            return any(e.get("aid") == "pmCount" for e in seen["r"]["elements"])
        self.assertTrue(wait_for(ready, 20), f"UIA never showed pmCount; last answer: {str(seen.get('r'))[:1500]}\nraw tree:\n{self.U.debug_tree(hwnd=hwnd)}")
        return int(hwnd), title, p

    def label(self, hwnd):
        return next(e["name"] for e in self.U.elements(hwnd)["elements"] if e.get("aid") == "pmLabel")

    def test_observe_is_grounded_timestamped_and_hides_passwords(self):
        hwnd, title, p = self.start("A")
        t0 = time.time()
        snap = self.O.observe(hwnd)
        self.assertGreaterEqual(snap.ts, t0 - 1)
        self.assertEqual(snap.sources[:2], ["win32", "uia"], snap.problems)
        self.assertEqual(snap.window["title"], title)
        self.assertEqual(snap.window["exe"].lower(), "powershell.exe")
        self.assertEqual(snap.window["pid"], p.pid)                       # the window belongs to the process we started
        count = snap.find({"aid": "pmCount"})
        self.assertEqual(len(count), 1)
        self.assertEqual((count[0]["type"], count[0]["name"], count[0]["enabled"]), ("Button", "Count", True))
        self.assertTrue(count[0]["rid"] and count[0]["rect"])
        self.assertFalse(snap.find({"aid": "pmOff"})[0]["enabled"])
        pw = snap.find({"aid": "pmPw"})[0]
        self.assertTrue(pw["password"])
        self.assertNotIn("value", pw)
        self.assertNotIn("secret-value", snap.to_text())                  # never read, never shown
        self.assertIn("#pmCount 'Count'", snap.to_text())

    def test_the_general_control_list_types_winforms_controls(self):
        """uia.nodes() (ui.elements, screen.context, the screen agent, ui.click) now reads WinForms controls as real buttons."""
        hwnd, _t, _p = self.start("A")
        nodes = self.U.nodes(hwnd=hwnd)
        got = {(n["role"], n["name"]) for n in nodes}
        self.assertIn(("push button", "Count"), got, nodes)
        self.assertIn(("check box", "Option"), got)
        self.assertTrue(any(n["role"] == "password text" for n in nodes), nodes)
        self.assertFalse(any("secret-value" in n["name"] for n in nodes))
        off = next(n for n in nodes if n["name"] == "Off")
        self.assertNotIn("enabled", off["states"])

    def test_ocr_reads_only_the_observed_window_and_is_labelled_a_guess(self):
        hwnd, _t, _p = self.start("O")
        self.d.focus_hwnd(hwnd, "", wait=5)
        snap = self.O.observe(hwnd, ocr=True)
        if "ocr" not in snap.sources:
            self.skipTest(f"Windows OCR is not available on this runner: {snap.problems}")
        self.assertTrue(snap.screenshot.endswith("-window.png"), snap.screenshot)
        from PIL import Image
        with Image.open(snap.screenshot) as im:
            self.assertLessEqual(im.width, snap.window["rect"][2] + 1)            # cropped to the window, not the desktop
        self.assertRegex(snap.ocr_text, r"(?i)count|rebuild|option")
        self.assertIn("[ocr, may misread]", snap.to_text())

    def test_invoke_is_verified_and_stays_inside_its_own_window(self):
        a, _ta, _pa = self.start("A")
        b, _tb, _pb = self.start("B")
        before = self.label(a)
        want = str(int(before) + 1)
        res = self.U.act("invoke", {"aid": "pmCount"}, a, expect={"aid": "pmLabel", "prop": "name", "equals": want})
        self.assertEqual(res["how"], "InvokePattern")
        self.assertTrue(res["expect"]["met"], res)
        self.assertEqual(self.label(a), want)
        self.assertEqual(self.label(b), "0")                              # same automation id in another window: untouched

    def test_ambiguous_disabled_and_password_targets_are_refused(self):
        hwnd, _t, _p = self.start("A")
        with self.assertRaises(self.U.UiaError) as e:
            self.U.act("invoke", {"name": "Same"}, hwnd)
        self.assertEqual(e.exception.code, "AMBIGUOUS")
        self.assertEqual(sorted(m["aid"] for m in e.exception.data["matches"]), ["pmSame1", "pmSame2"])
        self.assertEqual(self.label(hwnd), "0")                           # nothing was pressed
        res = self.U.act("invoke", {"aid": "pmSame2"}, hwnd, expect={"aid": "pmLabel", "prop": "name", "equals": "same2"})
        self.assertTrue(res["expect"]["met"])
        with self.assertRaises(self.U.UiaError) as e:
            self.U.act("invoke", {"aid": "pmOff"}, hwnd)
        self.assertEqual(e.exception.code, "DISABLED")
        with self.assertRaises(self.U.UiaError) as e:
            self.U.act("set_value", {"aid": "pmPw"}, hwnd, value="typed")
        self.assertEqual(e.exception.code, "PASSWORD_FIELD")

    def test_names_as_people_say_them(self):
        # "fill in the full name field with Ada" -> name 'full name'; the control is labelled 'Full name:'. Exact names still win,
        # and the loose match is equality only: 'same' still finds TWO buttons and is refused.
        hwnd, _t, _p = self.start("N")
        res = self.U.act("set_value", {"name": "full name", "type": "Edit"}, hwnd, value="Ada",
                         expect={"name": "full name", "type": "Edit", "prop": "value", "equals": "Ada"})
        self.assertTrue(res["expect"]["met"], res)
        res = self.U.act("invoke", {"name": "count"}, hwnd, expect={"aid": "pmLabel", "prop": "name", "equals": "1"})
        self.assertTrue(res["expect"]["met"], res)
        with self.assertRaises(self.U.UiaError) as e:
            self.U.act("invoke", {"name": "same"}, hwnd)
        self.assertEqual(e.exception.code, "AMBIGUOUS")
        with self.assertRaises(self.U.UiaError):
            self.U.act("invoke", {"name": "coun"}, hwnd)                   # never 'contains'

    def test_set_value_and_toggle_read_back(self):
        hwnd, _t, _p = self.start("A")
        text = "Pakman ✓ Größe 😀"
        res = self.U.act("set_value", {"aid": "pmText"}, hwnd, value=text, expect={"aid": "pmText", "prop": "value", "equals": text})
        self.assertTrue(res["expect"]["met"], res)
        self.assertEqual(res["after"]["value"], text)
        res = self.U.act("toggle", {"aid": "pmCheck"}, hwnd, expect={"aid": "pmCheck", "prop": "toggle", "equals": "On"})
        self.assertTrue(res["expect"]["met"], res)

    def test_stale_element_is_detected_and_the_fresh_control_is_used(self):
        hwnd, _t, _p = self.start("A")
        old = self.O.observe(hwnd).find({"aid": "pmCount"})[0]
        self.U.act("invoke", {"aid": "pmRebuild"}, hwnd)                  # pmCount is destroyed and re-created elsewhere
        fresh = wait_for(lambda: [e for e in self.U.elements(hwnd)["elements"] if e.get("aid") == "pmCount" and e.get("rid") != old["rid"]], 10)
        self.assertTrue(fresh, "the button was not re-created")
        res = self.U.act("invoke", {"aid": "pmCount"}, hwnd, observed=old, expect={"aid": "pmLabel", "prop": "name", "equals": "1"})
        self.assertTrue(res["stale"], res)
        self.assertTrue(res["moved"], res)
        self.assertTrue(res["expect"]["met"], res)
        self.assertIn("re-created since it was observed", self.U.describe_act(res, "invoke", {"aid": "pmCount"}))

    def test_a_vanished_control_and_a_closed_window_fail_honestly(self):
        hwnd, _t, p = self.start("A")
        self.U.act("invoke", {"aid": "pmRemove"}, hwnd)
        self.assertTrue(wait_for(lambda: not any(e.get("aid") == "pmCount" for e in self.U.elements(hwnd)["elements"]), 10))
        with self.assertRaises(self.U.UiaError) as e:
            self.U.act("invoke", {"aid": "pmCount"}, hwnd)
        self.assertEqual(e.exception.code, "NOT_FOUND")
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        self.assertTrue(wait_for(lambda: not __import__("ctypes").windll.user32.IsWindow(hwnd), 15))
        with self.assertRaises(self.U.UiaError) as e:
            self.U.act("invoke", {"aid": "pmSame1"}, hwnd)
        self.assertEqual(e.exception.code, "NO_WINDOW")


@unittest.skipUnless(WIN, "real Windows UI Automation")
class ThroughTheTools(PMCase, RealTestWindow):
    """The same window driven through Pakman's registered tools (Guardian, scopes and all), as the model would."""

    def setUp(self):
        PMCase.setUp(self)
        RealTestWindow.setUp(self)
        self.app = self.make_app()

    def tearDown(self):
        RealTestWindow.tearDown(self)

    def call(self, name, args):
        from pacman_ai.ext.registry import CallContext
        return self.app.registry.call(name, args, CallContext(AlwaysYes(), "user"))

    def test_observe_then_act_with_a_verified_postcondition(self):
        hwnd, title, _p = self.start("T")
        r = self.call("screen.observe", {"window": title})
        self.assertTrue(r.ok, r.output)
        self.assertIn("#pmCount 'Count'", r.output)
        self.assertIn("[win32]", r.output)
        r = self.call("ui.act", {"action": "invoke", "automation_id": "pmCount", "window": title,
                                 "expect_automation_id": "pmLabel", "expect_prop": "name", "expect_equals": "1"})
        self.assertTrue(r.ok, r.output)
        self.assertIn("VERIFIED", r.output)
        self.assertEqual(self.label(hwnd), "1")
        r = self.call("ui.act", {"action": "invoke", "automation_id": "pmCount", "window": title,
                                 "expect_automation_id": "pmLabel", "expect_prop": "name", "expect_equals": "99"})
        self.assertFalse(r.ok)                                            # it pressed, but the claimed result never appeared
        self.assertIn("NOT VERIFIED", r.output)

    def test_ui_invoke_by_name_uses_native_uia(self):
        hwnd, title, _p = self.start("I")
        self.d.focus(title, wait=5)
        if self.d.foreground() != hwnd:
            self.skipTest("the test window could not be brought to the front on this runner")
        r = self.call("ui.invoke", {"name": "Count", "role": "push button"})
        self.assertTrue(r.ok, r.output)
        self.assertIn("InvokePattern", r.output)
        self.assertTrue(wait_for(lambda: self.label(hwnd) == "1", 5), self.label(hwnd))

    def test_where_do_i_click_finds_the_real_control_and_points_at_it(self):
        hwnd, title, _p = self.start("W")
        r = self.call("screen.where", {"goal": "count", "window": title, "point": True})
        self.assertTrue(r.ok, r.output)
        self.assertIn("button 'Count'", r.output)
        self.assertIn("id #pmCount", r.output)
        self.assertIn("moved the pointer", r.output)
        from pacman_ai.computer import mouse
        x, y = mouse._win_pos()
        under = self.U.element_at(x, y)                                   # the pointer really is on that button
        self.assertEqual(((under or {}).get("element") or {}).get("name"), "Count", under)
        self.assertEqual(self.label(hwnd), "0")                           # pointing never clicks
        r = self.call("screen.where", {"goal": "off", "window": title})
        self.assertIn("greyed-out button 'Off'", r.output)                # disabled: said honestly, not offered
        r = self.call("screen.where", {"goal": "secret value", "window": title})
        self.assertNotIn("secret-value", r.output)                        # a password box is never read out

    def test_indicators_tabs_progress_status_and_an_open_dialog(self):
        script = os.path.join(self.dir, "indicators.ps1")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(INDICATORS)
        title = f"Pakman indicators {os.getpid()}"
        p = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", script, "-Title", title])
        self.procs.append(p)
        hwnd = wait_for(lambda: next((h for h, t in self.d._windows() if t == title), 0), 40)
        self.assertTrue(hwnd, "indicator window never appeared")
        snap = {}

        def ready():
            snap["s"] = self.O.observe(hwnd)
            text = "\n".join(self.O.overview(snap["s"]))
            return "message box" in text and "Progress" in text and "Status bar" in text
        ok = wait_for(ready, 25, 0.5)
        lines = self.O.overview(snap["s"])
        self.assertTrue(ok, f"overview: {lines}\nelements: {str(snap['s'].elements)[:1500]}\nwindow: {snap['s'].window}")
        text = "\n".join(lines)
        self.assertIn("Open message box: 'Pakman confirm test'", text)
        self.assertIn("Advanced (selected)", text)
        self.assertNotIn("General (selected)", text)
        self.assertIn("Progress", text)
        self.assertIn(": 40%", text)                                       # 80 of 0..200, read through RangeValuePattern
        self.assertIn("Ready to sync", text)
        r = self.call("screen.observe", {"window": title})                 # the same overview reaches the model through the tool
        self.assertIn("[overview] Open message box", r.output)

    def test_a_mission_click_waits_for_a_late_window_and_presses_once(self):
        """Blueprint 113 on real Windows: the mission's ui.act starts BEFORE the window exists. Its target lookups fail without
        doing anything, so the runtime looks again; the press happens exactly once (the counter ends at 1, not more)."""
        import threading
        title = f"Pakman UIA test L {os.getpid()}"
        rt = self.app.opmissions
        rt.backoff_base = 2.0                                               # waits 2, 4, 8 s: room for PowerShell + WinForms to start
        mid = rt.create("press Count in a window that is still opening",
                        [{"tool": "ui.act", "args": {"action": "invoke", "automation_id": "pmCount", "window": title,
                                                     "expect_automation_id": "pmLabel", "expect_prop": "name", "expect_equals": "1"}}],
                        specialist="windows_operator", interactive=False, start=True)
        threading.Timer(3.0, lambda: self.procs.append(subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", self.script, "-Title", title]))).start()
        approvals, end = 0, time.time() + 90
        while time.time() < end:
            state = rt.wait(mid, 60, until={"completed", "failed", "blocked", "cancelled", "awaiting_approval", "partial"})
            if state != "awaiting_approval" or approvals > 5:
                break
            approvals += 1
            rt.approve(mid)                                                 # pressing a button asks first (exact args, single use)
        journal = rt.journal(mid)
        self.assertEqual(state, "completed", [(j["event"], str(j)[:200]) for j in journal])
        self.assertLessEqual(approvals, 1)                                  # one OK for one press, not one per lookup
        self.assertTrue(any(j["event"] == "step_retry" and "nothing was done" in str(j) for j in journal), journal)
        hwnd = wait_for(lambda: next((h for h, t in self.d._windows() if t == title), 0), 10)
        time.sleep(1.0)
        self.assertEqual(self.label(int(hwnd)), "1")                        # pressed once - the waits never pressed anything

    def test_a_real_notification_shows_up_in_the_overview(self):
        """A real Windows toast from PowerShell's app id. Windows Server runners may not display toasts at all: then this
        skips with the reason (never passes without seeing one)."""
        marker = f"Pakman toast test {os.getpid()}"
        ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
              "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
              f"$x = $t.GetElementsByTagName('text'); $x.Item(0).AppendChild($t.CreateTextNode('{marker}')) | Out-Null;"
              "$x.Item(1).AppendChild($t.CreateTextNode('Build finished')) | Out-Null;"
              "$n = [Windows.UI.Notifications.ToastNotification]::new($t);"
              "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
              "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($n)")
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            self.skipTest(f"this Windows can't raise a toast: {(r.stderr or r.stdout)[:200]}")
        got = wait_for(lambda: [t for t in self.O.visible_toasts() if marker in t.get("text", "")], 12, 0.4)
        if not got:
            self.skipTest("no toast window appeared on this runner (Windows Server may not display notifications)")
        self.assertIn("Build finished", got[0]["text"])
        snap = self.O.observe()
        self.assertTrue(any(marker in line for line in self.O.overview(snap)), self.O.overview(snap))

    def test_a_plain_mouse_click_is_re_observed(self):
        hwnd, title, _p = self.start("M")
        self.d.focus_hwnd(hwnd, title, wait=5)
        btn = next(e for e in self.U.elements(hwnd)["elements"] if e.get("aid") == "pmCount")
        x, y, w, h = btn["rect"]
        r = self.call("mouse.click", {"x": x + w // 2, "y": y + h // 2})
        self.assertTrue(r.ok, r.output)
        self.assertIn("on Button 'Count'", r.output)
        self.assertIn("'0' -> '1'", r.output)                          # the label's change was seen after the click
        self.assertEqual(self.label(hwnd), "1")

    # the inherited RealTestWindow tests run once in the plain class; don't repeat them here
    test_observe_is_grounded_timestamped_and_hides_passwords = None
    test_invoke_is_verified_and_stays_inside_its_own_window = None
    test_ambiguous_disabled_and_password_targets_are_refused = None
    test_set_value_and_toggle_read_back = None
    test_stale_element_is_detected_and_the_fresh_control_is_used = None
    test_a_vanished_control_and_a_closed_window_fail_honestly = None
    test_the_general_control_list_types_winforms_controls = None
    test_ocr_reads_only_the_observed_window_and_is_labelled_a_guess = None


@unittest.skipUnless(WIN, "real Windows mouse input")
class RealMouse(unittest.TestCase):
    """The real mouse (SetCursorPos + SendInput through computer/mouse.py, not a fake user32): move onto a button found by
    UIA, click it, and read the effect back through UIA - the click really reached the right control."""
    setUp, tearDown, start, label = RealTestWindow.setUp, RealTestWindow.tearDown, RealTestWindow.start, RealTestWindow.label

    def test_move_and_click_a_real_button(self):
        from pacman_ai.computer import mouse
        hwnd, _title, _p = self.start("mouse")
        self.d.focus_hwnd(hwnd)
        btn = next(e for e in self.U.elements(hwnd)["elements"] if e.get("aid") == "pmCount")
        x, y, w, h = btn["rect"]
        cx, cy = x + w // 2, y + h // 2
        before = self.label(hwnd)
        mouse.move(cx, cy)
        import ctypes
        pt = (ctypes.c_long * 2)()
        ctypes.windll.user32.GetCursorPos(pt)
        self.assertEqual((pt[0], pt[1]), (cx, cy))                       # the cursor is really there
        mouse.click(cx, cy)
        after = wait_for(lambda: self.label(hwnd) if self.label(hwnd) != before else "", 5)
        self.assertEqual(after, str(int(before) + 1), "the click didn't reach the button")
        print(f"\nREAL MOUSE: moved to ({cx},{cy}), clicked pmCount; label {before} -> {after}")
