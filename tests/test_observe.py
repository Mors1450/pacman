"""Observe API and UIA action contract (core/observe.py, winapp/uia.py) - the pure parts, everywhere.

The real Windows behaviour (a WinForms test window, real UI Automation) is in test_uia_act_win.py (CI-Windows).
Here the win32/UIA readers are injected test doubles (labelled), to prove the snapshot contract: timestamps, source labels,
private windows not read, a process mismatch dropping controls, stale detection, selector rules and honest reporting."""
import unittest
from unittest import mock

from base import AlwaysYes, PMCase

from pacman_ai.core import observe as O
from pacman_ai.winapp import uia as U

WIN = {"hwnd": 77, "title": "Report.docx - Word", "exe": "WINWORD.EXE", "pid": 900, "class": "OpusApp", "foreground": True}
ELS = [{"aid": "save", "rid": "42.1", "name": "Save", "type": "Button", "rect": [10, 10, 40, 20], "enabled": True, "offscreen": False},
       {"aid": "", "rid": "42.2", "name": "Bold", "type": "Button", "rect": [60, 10, 40, 20], "enabled": False, "offscreen": False},
       {"aid": "pw", "rid": "42.3", "name": "Password", "type": "Edit", "rect": [60, 40, 90, 20], "enabled": True, "offscreen": False,
        "password": True},
       {"aid": "hidden", "rid": "42.4", "name": "Hidden", "type": "Button", "rect": None, "enabled": True, "offscreen": True}]


def fake_uia(pid=900):                     # MOCK UI Automation reader
    return lambda hwnd, n: {"ok": True, "window": {"hwnd": hwnd, "class": "OpusApp", "pid": pid, "rect": [0, 0, 800, 600], "framework": "Win32"},
                            "elements": ELS}


class Snapshots(unittest.TestCase):
    def setUp(self):
        O._cache.clear()

    def obs(self, **kw):
        kw.setdefault("identity", lambda h: dict(WIN, hwnd=h))
        kw.setdefault("uia_elements", fake_uia())
        kw.setdefault("private_fn", lambda t, e: False)
        return O.observe(77, **kw)

    def test_timestamped_and_source_labelled(self):
        s = self.obs(now=lambda: 1000.0)
        self.assertEqual(s.ts, 1000.0)
        self.assertEqual(s.sources, ["win32", "uia"])
        self.assertEqual(s.window["rect"], [0, 0, 800, 600])
        t = s.to_text()
        self.assertIn("[win32] window 77: 'Report.docx - Word' - WINWORD.EXE (pid 900", t)
        self.assertIn("[uia] Button #save 'Save' at [10, 10, 40, 20]", t)
        self.assertIn("'Bold' at [60, 10, 40, 20] (disabled)", t)
        self.assertNotIn("Hidden", t)                                          # off-screen controls are not offered
        self.assertTrue(s.stale(30, now=1031.0))
        self.assertFalse(s.stale(30, now=1029.0))

    def test_ocr_is_labelled_as_a_guess(self):
        s = self.obs(ocr=True, ocr_fn=lambda: "Quarterly report")
        self.assertIn("ocr", s.sources)
        self.assertIn("[ocr, may misread] Quarterly report", s.to_text())

    def test_private_windows_give_identity_only(self):
        called = []
        s = self.obs(private_fn=lambda t, e: True, uia_elements=lambda h, n: called.append(h), ocr=True, ocr_fn=lambda: called.append("ocr"))
        self.assertTrue(s.private)
        self.assertEqual((s.elements, s.ocr_text, called), ([], "", []))
        self.assertIn("private window", s.to_text())

    def test_controls_from_another_process_are_dropped(self):
        s = self.obs(uia_elements=fake_uia(pid=1234))
        self.assertEqual(s.elements, [])
        self.assertTrue(any("different process" in p for p in s.problems))

    def test_failures_are_reported_not_hidden(self):
        def boom(h, n):
            raise U.UiaError("TIMEOUT", "UI Automation didn't answer within 20 s")
        s = self.obs(uia_elements=boom)
        self.assertEqual(s.sources, ["win32"])
        self.assertIn("(not read: UI Automation: TIMEOUT", s.to_text())

    def test_cache_gives_the_observed_element_only_when_fresh_and_unique(self):
        t = [1000.0]
        self.obs(now=lambda: t[0])
        with mock.patch.object(O.time, "time", lambda: 1005.0):
            self.assertEqual(O.observed_element(77, {"aid": "save"})["rid"], "42.1")
            self.assertIsNone(O.observed_element(77, {"name": "Nope"}))
        with mock.patch.object(O.time, "time", lambda: 1100.0):
            self.assertIsNone(O.observed_element(77, {"aid": "save"}))           # stale: never reused for an action


class SelectorsAndResults(unittest.TestCase):
    def test_selector_prefers_ids_and_normalises_roles(self):
        self.assertEqual(U.selector("btnSave", "", "button"), {"aid": "btnSave", "type": "Button"})
        self.assertEqual(U.selector("", "Save", "check box"), {"name": "Save", "type": "CheckBox"})
        with self.assertRaises(ValueError):
            U.selector("", "")
        with self.assertRaises(ValueError):
            U.selector("x", "", "Button; rm")

    @unittest.skipIf(__import__("os").name == "nt", "off Windows only")
    def test_off_windows_it_says_unsupported(self):
        with self.assertRaises(U.UiaError) as e:
            U.elements(1)
        self.assertEqual(e.exception.code, "UNSUPPORTED")

    def test_act_validates_before_running_anything(self):
        with self.assertRaises(ValueError):
            U.act("drag", {"aid": "x"})
        with self.assertRaises(ValueError):
            U.act("invoke", {"aid": "x"}, expect={"aid": "y", "prop": "colour", "equals": "red"})

    def test_native_answer_becomes_ui_nodes(self):
        res = {"window": {"title": "Calc"}, "elements": ELS + [{"aid": "t", "name": "Total", "type": "Text", "rect": [1, 1, 5, 5],
                                                                "enabled": True, "offscreen": False}]}
        nodes = U.from_native(res)
        self.assertEqual([(n["role"], n["name"]) for n in nodes], [("push button", "Save"), ("push button", "Bold"), ("password text", "Password")])
        self.assertEqual(nodes[0]["states"], {"showing", "enabled"})
        self.assertEqual(nodes[1]["states"], {"showing"})                  # disabled
        self.assertEqual(nodes[0]["app"], "Calc")

    def test_old_role_names_still_work(self):
        self.assertEqual(U.selector("", "OK", "push button")["type"], "Button")
        self.assertEqual(U.selector("", "General", "page tab")["type"], "TabItem")

    def test_report_is_honest(self):
        self.assertIn("VERIFIED", U.describe_act({"how": "InvokePattern", "expect": {"met": True}}, "invoke", {"aid": "ok"}))
        line = U.describe_act({"how": "InvokePattern", "stale": True, "expect": {"met": False, "seen": {"name": "0"}}}, "invoke", {"aid": "ok"})
        self.assertIn("re-created since it was observed", line)
        self.assertIn("NOT VERIFIED", line)


class Tools(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        O._cache.clear()

    def call(self, name, args):
        from pacman_ai.ext.registry import CallContext
        return self.app.registry.call(name, args, CallContext(AlwaysYes(), "user"))

    def test_an_ambiguous_window_title_is_refused(self):
        from pacman_ai.winapp import desktop_win
        with mock.patch.object(desktop_win, "_windows", lambda: [(1, "Notes - Notepad"), (2, "Notes old - Notepad")]):
            r = self.call("ui.act", {"action": "invoke", "automation_id": "x", "window": "Notes"})
        self.assertFalse(r.ok)
        self.assertIn("matches 2 windows", r.output)

    def test_several_matches_the_one_in_front_wins_otherwise_refused(self):
        from pacman_ai.core import observe as O2
        wins = [(1, "Untitled - Notepad"), (2, "Untitled - Notepad")]
        with mock.patch.object(O2, "foreground_hwnd", lambda: 2):
            self.assertEqual(O2.find_window("notepad", wins), 2)            # just opened, in front
        with mock.patch.object(O2, "foreground_hwnd", lambda: 9):
            with self.assertRaises(RuntimeError):
                O2.find_window("notepad", wins)                             # neither is in front: say which

    def test_unseen_postcondition_is_never_reported_as_success(self):
        from pacman_ai.winapp import desktop_win
        res = {"ok": True, "how": "InvokePattern", "stale": False, "moved": False, "expect": {"met": False, "seen": {"name": "0"}}}
        with mock.patch.object(desktop_win, "_windows", lambda: [(5, "Counter")]), \
                mock.patch.object(U, "act", lambda *a, **k: res), mock.patch.object(O, "observe", lambda *a, **k: None):
            r = self.call("ui.act", {"action": "invoke", "automation_id": "count", "window": "Counter", "expect_automation_id": "label",
                                     "expect_prop": "name", "expect_equals": "1"})
        self.assertFalse(r.ok)
        self.assertIn("NOT VERIFIED", r.output)

    def test_observed_element_is_passed_for_stale_detection(self):
        from pacman_ai.winapp import desktop_win
        O.remember(O.Snapshot(ts=__import__("time").time(), window={"hwnd": 5}, elements=[ELS[0]]))
        seen = {}

        def act(action, sel, hwnd, **k):
            seen.update(k, hwnd=hwnd, sel=sel)
            return {"ok": True, "how": "InvokePattern", "stale": True, "after": {"name": "Save"}, "window_alive": True}
        with mock.patch.object(desktop_win, "_windows", lambda: [(5, "Counter")]), mock.patch.object(U, "act", act), \
                mock.patch.object(O, "observe", lambda *a, **k: None):
            r = self.call("ui.act", {"action": "invoke", "automation_id": "save", "window": "Counter"})
        self.assertTrue(r.ok, r.output)
        self.assertEqual(seen["observed"]["rid"], "42.1")
        self.assertIn("re-created", r.output)

    def test_ui_invoke_falls_back_only_when_native_cannot_find_it(self):
        legacy = []
        with mock.patch.object(O, "foreground_hwnd", lambda: 9), \
                mock.patch.object(U, "act", mock.Mock(side_effect=U.UiaError("NOT_FOUND", "no matching control"))), \
                mock.patch.object(U, "invoke", lambda n, r="": legacy.append(n) or "opened native menu"):
            r = self.call("ui.invoke", {"name": "File", "role": "menu item"})
        self.assertTrue(r.ok, r.output)
        self.assertEqual(legacy, ["File"])
        with mock.patch.object(O, "foreground_hwnd", lambda: 9), \
                mock.patch.object(U, "act", mock.Mock(side_effect=U.UiaError("DISABLED", "the control is disabled"))), \
                mock.patch.object(U, "invoke", lambda n, r="": legacy.append(n) or "x"):
            r = self.call("ui.invoke", {"name": "Save"})
        self.assertFalse(r.ok)                                             # a refusal is never retried another way
        self.assertIn("DISABLED", r.output)
        self.assertEqual(legacy, ["File"])

    def test_typing_bound_to_a_window_refuses_rather_than_type_elsewhere(self):
        from pacman_ai.computer import apps
        from pacman_ai.winapp import desktop_win
        typed = []
        with mock.patch.object(desktop_win, "_windows", lambda: [(1, "a - Notepad"), (2, "b - Notepad")]), \
                mock.patch.object(apps, "type_text", lambda t, *a: typed.append(t) or "typed"):
            r = self.call("app.type", {"text": "secret plan", "window": "Notepad"})
        self.assertFalse(r.ok)
        self.assertEqual(typed, [])                                         # ambiguous target: nothing typed anywhere

        def refuse(h, title="", wait=2.0):
            raise RuntimeError(f"Windows didn't let me bring '{title}' to the front")
        with mock.patch.object(desktop_win, "_windows", lambda: [(1, "a - Notepad")]), mock.patch.object(desktop_win, "focus_hwnd", refuse), \
                mock.patch.object(apps, "type_text", lambda t, *a: typed.append(t) or "typed"):
            r = self.call("app.type", {"text": "x", "window": "Notepad"})
        self.assertFalse(r.ok)
        self.assertEqual(typed, [])
        with mock.patch.object(desktop_win, "_windows", lambda: [(1, "a - Notepad")]), \
                mock.patch.object(desktop_win, "focus_hwnd", lambda h, t="", wait=2.0: "focused"), \
                mock.patch.object(apps, "type_text", lambda t, *a: typed.append(t) or "typed 1 characters"):
            r = self.call("app.type", {"text": "y", "window": "Notepad"})
        self.assertTrue(r.ok, r.output)
        self.assertIn("into 'a - Notepad', checked in front", r.output)

    def test_scopes(self):
        from pacman_ai.core import specialists as SP
        self.assertTrue(SP.get("verification_agent").allows("screen.observe"))
        self.assertFalse(SP.get("verification_agent").allows("ui.act"))          # the verifier only reads
        self.assertTrue(SP.get("windows_operator").allows("ui.act"))
        self.assertTrue(SP.get("windows_operator").allows("dialog.file"))      # Save As / Open dialogs are desktop work
        self.assertFalse(SP.get("research_agent").allows("ui.act"))


class VerificationSettles(PMCase):
    """A desktop result often appears a moment after the action: tool/file checks re-check (read-only) up to verify.wait."""
    def test_a_file_that_appears_late_passes_and_one_that_never_appears_fails(self):
        import os
        import tempfile
        import threading
        import time as _t
        from pacman_ai.core.actions import ActionSpec
        app = self.make_app()
        d = tempfile.mkdtemp()
        late = os.path.join(d, "late.txt")
        threading.Timer(0.8, lambda: open(late, "w").write("ok")).start()
        spec = ActionSpec.from_dict({"tool": "fs.list", "args": {}, "verify": {"kind": "file_exists", "path": late, "wait": 5}})
        t0 = _t.monotonic()
        v = app.opmissions.verify(spec, "")
        self.assertEqual(v.status, "passed", v)
        self.assertIn("seen after", v.evidence)
        spec = ActionSpec.from_dict({"tool": "fs.list", "args": {}, "verify": {"kind": "file_exists", "path": late + ".never", "wait": 1}})
        t0 = _t.monotonic()
        self.assertEqual(app.opmissions.verify(spec, "").status, "failed")
        self.assertLess(_t.monotonic() - t0, 3)
        with self.assertRaises(ValueError):
            ActionSpec.from_dict({"tool": "fs.list", "verify": {"kind": "file_exists", "path": late, "wait": "soon"}})


class UiVerification(unittest.TestCase):
    """Mission verify kind 'ui': a read-only postcondition read from a FRESH observation (MOCK observations here; the real one
    runs in test_multiapp_mission_win.py on CI-Windows)."""
    def snap(self, private=False, elements=None, sources=("win32", "uia")):
        return O.Snapshot(ts=1.0, window={"hwnd": 5, "title": "Untitled - Notepad"}, private=private, elements=elements if elements is not None else
                          [{"aid": "15", "type": "Edit", "name": "Text Editor", "value": "Pakman wrote this"}], sources=list(sources))

    def test_passes_fails_and_refuses_honestly(self):
        wins = [(5, "Untitled - Notepad")]
        with mock.patch("pacman_ai.winapp.desktop_win._windows", lambda: wins):
            self.assertEqual(O.check_ui("Notepad", {"type": "Edit"}, "value", "Pakman", "contains", lambda h: self.snap())[0], "passed")
            self.assertEqual(O.check_ui("Notepad", {"aid": "15"}, "value", "Pakman", "equals", lambda h: self.snap())[0], "failed")
            self.assertEqual(O.check_ui("Notepad", {"type": "Edit"}, "value", "x", "contains", lambda h: self.snap(private=True))[0], "unverified")
            self.assertEqual(O.check_ui("Notepad", {"type": "Edit"}, "value", "x", "contains", lambda h: self.snap(sources=("win32",)))[0], "unverified")
            self.assertEqual(O.check_ui("Word", {"type": "Edit"}, "value", "x", "contains", lambda h: self.snap())[0], "failed")

    def test_spec_validation(self):
        from pacman_ai.core.actions import VerifySpec
        v = VerifySpec.from_dict({"kind": "ui", "args": {"window": "Notepad", "role": "edit", "match": "contains"}, "text": "hi"})
        self.assertEqual(v.kind, "ui")
        for bad in ({"window": "Notepad"}, {"role": "edit", "prop": "colour"}, {"role": "edit", "match": "regex"}):
            with self.assertRaises(ValueError):
                VerifySpec.from_dict({"kind": "ui", "args": bad})


class OcrCrop(unittest.TestCase):
    def test_only_the_observed_window_is_kept(self):
        import os
        import tempfile
        from PIL import Image
        d = tempfile.mkdtemp()
        full = os.path.join(d, "shot.png")
        Image.new("RGB", (400, 300), "white").save(full)
        out = O.crop_to_window(full, [-50, 20, 100, 60], origin=(-100, 0))     # second monitor on the left
        self.assertFalse(os.path.exists(full))                                 # the full desktop image is not kept
        with Image.open(out) as im:
            self.assertEqual(im.size, (100, 60))
        self.assertEqual(O.crop_to_window(out, None), out)                     # unknown rectangle: unchanged


class WatchedClicks(PMCase):
    """Coordinate clicks: observe before, re-observe after (MOCK UIA here; the real window is in test_uia_act_win.py)."""
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def call(self, name, args):
        from pacman_ai.ext.registry import CallContext
        return self.app.registry.call(name, args, CallContext(AlwaysYes(), "user"))

    def test_describe_change(self):
        b = {"a|1": ("Text", "0", None, None, True), "b|2": ("CheckBox", "Option", None, "Off", True)}
        a = {"a|1": ("Text", "1", None, None, True), "b|2": ("CheckBox", "Option", None, "On", True), "c|3": ("Button", "New", None, None, True)}
        ch = U.describe_change(b, a, "Form", "Form")
        self.assertIn("Text '0': text '0' -> '1'", ch)
        self.assertIn("CheckBox 'Option': state 'Off' -> 'On'", ch)
        self.assertIn("1 control(s) appeared, 0 disappeared", ch)
        self.assertEqual(U.describe_change(b, None), ["the window closed"])
        self.assertEqual(U.describe_change(b, dict(b), "Form", "Form"), [])

    def test_click_reports_what_changed_or_that_nothing_did(self):
        from pacman_ai.computer import mouse
        states = iter([{"elements": [{"aid": "l", "rid": "1", "type": "Text", "name": "0"}]},
                       {"window": {"title": "Form"}, "elements": [{"aid": "l", "rid": "1", "type": "Text", "name": "1"}]}])
        clicks = []
        with mock.patch.object(U, "element_at", lambda x, y: {"window": {"hwnd": 7, "title": "Form"}, "element": {"type": "Button", "name": "Count"}}), \
                mock.patch.object(U, "elements", lambda h, *a: next(states)), mock.patch.object(mouse, "click", lambda *a: clicks.append(a) or "clicked left at (5, 5)"), \
                mock.patch("ctypes.windll", mock.Mock(user32=mock.Mock(IsWindow=lambda h: True)), create=True):
            r = self.call("mouse.click", {"x": 5, "y": 5})
        self.assertTrue(r.ok, r.output)
        self.assertIn("on Button 'Count'", r.output)
        self.assertIn("afterwards: Text '0': text '0' -> '1'", r.output)
        same = {"elements": [{"aid": "l", "rid": "1", "type": "Text", "name": "0"}]}
        with mock.patch.object(U, "element_at", lambda x, y: {"window": {"hwnd": 7, "title": "Form"}, "element": {"type": "Button", "name": "Count"}}), \
                mock.patch.object(U, "elements", lambda h, *a: same), mock.patch.object(mouse, "click", lambda *a: "clicked left at (5, 5)"), \
                mock.patch("ctypes.windll", mock.Mock(user32=mock.Mock(IsWindow=lambda h: True)), create=True):
            r = self.call("mouse.click", {"x": 5, "y": 5})
        self.assertIn("no visible change in that window (it may still have worked)", r.output)

    def test_click_by_name_refuses_when_something_else_is_there_now(self):
        from pacman_ai.computer import mouse, uitree
        els = uitree.build([{"role": "push button", "name": "Save", "x": 100, "y": 50, "w": 60, "h": 20, "app": "x", "states": {"showing", "enabled"}}], (1920, 1080))
        clicks = []
        with mock.patch.object(uitree, "available", lambda: True), mock.patch.object(uitree, "snapshot", lambda *a, **k: els), \
                mock.patch.object(mouse, "screen_size", lambda: (1920, 1080)), mock.patch.object(mouse, "click", lambda *a: clicks.append(a)), \
                mock.patch.object(U, "element_at", lambda x, y: {"window": {"hwnd": 7, "title": "x"}, "element": {"type": "Button", "name": "Delete all"}}):
            r = self.call("ui.click", {"name": "Save"})
        self.assertFalse(r.ok)
        self.assertIn("something else is at that spot now", r.output)
        self.assertEqual(clicks, [])

    def test_drag_is_observed_too(self):
        from pacman_ai.computer import mouse
        states = iter([{"elements": [{"aid": "s", "rid": "1", "type": "Slider", "name": "Volume", "value": "10"}]},
                       {"window": {"title": "Mixer"}, "elements": [{"aid": "s", "rid": "1", "type": "Slider", "name": "Volume", "value": "60"}]}])
        drags = []
        with mock.patch.object(U, "element_at", lambda x, y: {"window": {"hwnd": 9, "title": "Mixer"}, "element": {"type": "Slider", "name": "Volume"}}), \
                mock.patch.object(U, "elements", lambda h, *a: next(states)), mock.patch.object(mouse, "drag", lambda *a: drags.append(a) or "dragged"), \
                mock.patch("ctypes.windll", mock.Mock(user32=mock.Mock(IsWindow=lambda h: True)), create=True):
            r = self.call("mouse.drag", {"x1": 10, "y1": 10, "x2": 60, "y2": 10})
        self.assertTrue(r.ok, r.output)
        self.assertEqual(len(drags), 1)
        self.assertIn("Slider 'Volume': value '10' -> '60'", r.output)


class WhereDoIClick(unittest.TestCase):
    """screen.where's pure part: grounded matches from a Snapshot (labelled test data, no real screen)."""
    def snap(self, els, private=False):
        return O.Snapshot(ts=1.0, window={"title": "Report.docx - Word", "rect": [0, 0, 900, 600]}, private=private, elements=els)

    def test_finds_by_name_and_synonym_and_places_it(self):
        s = self.snap(ELS + [{"aid": "opts", "name": "Options", "type": "MenuItem", "rect": [850, 560, 40, 20], "enabled": True}])
        r = O.where(s, "save this")
        self.assertEqual(r["matches"][0]["name"], "Save")
        self.assertEqual(r["matches"][0]["center"], [30, 20])
        self.assertEqual(r["matches"][0]["area"], "top left")
        r = O.where(s, "preferences")                                     # synonym -> Options
        self.assertEqual(r["matches"][0]["name"], "Options")
        self.assertEqual(r["matches"][0]["area"], "bottom right")
        self.assertIn("menuitem 'Options'", O.where_text(r, "preferences"))

    def test_disabled_hidden_and_password_controls(self):
        s = self.snap(ELS)
        r = O.where(s, "bold")
        self.assertEqual(r["matches"], [])
        self.assertIn("greyed-out button 'Bold'", O.where_text(r, "bold"))
        self.assertEqual(O.where(s, "hidden")["matches"], [])             # offscreen is never offered
        self.assertEqual(O.where(s, "password")["matches"], [])           # password boxes are skipped entirely
        self.assertIn("can't find anything", O.where_text(O.where(s, "launch rockets"), "launch rockets"))

    def test_private_window_is_not_read(self):
        self.assertIn("private", O.where_text(O.where(self.snap(ELS, private=True), "save"), "save"))


class Overview(unittest.TestCase):
    """Blueprint 74: grouped kinds of controls from a Snapshot (labelled test data)."""
    def test_groups_dialogs_tabs_fields_progress_and_status(self):
        els = ELS + [
            {"name": "General", "type": "TabItem", "rect": [0, 0, 50, 20], "selected": False},
            {"name": "Advanced", "type": "TabItem", "rect": [50, 0, 50, 20], "selected": True},
            {"name": "Copying", "type": "ProgressBar", "rect": [0, 100, 200, 20], "range": [30.0, 0.0, 60.0]},
            {"name": "", "type": "StatusBar", "rect": [0, 580, 900, 20]},
            {"name": "3 items", "type": "Text", "rect": [5, 582, 60, 16]},
            {"name": "Elsewhere", "type": "Text", "rect": [5, 300, 60, 16]},
            {"name": "Wrap", "type": "CheckBox", "rect": [0, 200, 60, 16], "toggle": "On"}]
        s = O.Snapshot(ts=1.0, window={"title": "T", "dialogs": [{"title": "Replace file?", "class": "#32770", "message_box": True}]}, elements=els)
        text = "\n".join(O.overview(s))
        self.assertIn("Open message box: 'Replace file?'", text)
        self.assertIn("Tabs: General, Advanced (selected)", text)
        self.assertIn("Progress 'Copying': 50%", text)
        self.assertIn("Status bar: '3 items'", text)
        self.assertNotIn("Elsewhere", text.split("Status bar")[1])
        self.assertIn("Password (password, not read)", text)
        self.assertIn("greyed out: Bold", text)
        self.assertIn("Wrap = On", text)
        self.assertNotIn("Hidden", text)
        self.assertIn("[overview] Tabs:", s.to_text())

    def test_private_window_has_no_overview(self):
        self.assertEqual(O.overview(O.Snapshot(ts=1.0, private=True, elements=ELS)), [])


class Notifications(unittest.TestCase):
    """Blueprint 74: notifications on screen (window list, identity and UIA are labelled FAKES; real ones on CI-Windows)."""
    WINDOWS = [(11, "Windows.UI.Core.CoreWindow", "New notification"), (12, "Notepad", "notes - Notepad"),
               (13, "Windows.UI.Core.CoreWindow", "Calculator")]

    def ident(self, h):
        return {11: {"exe": r"C:\Windows\SystemApps\ShellExperienceHost.exe"}, 13: {"exe": r"C:\Program Files\WindowsApps\Calc.exe"}}[h]

    def els(self, h, n):
        return {"elements": [{"type": "Text", "name": "Outlook"}, {"type": "Text", "name": "Meeting in 5 minutes"},
                             {"type": "Button", "name": "Dismiss"}, {"type": "Text", "name": "Outlook"}]}

    def test_shell_notifications_are_read_and_others_ignored(self):
        got = O.visible_toasts(windows=lambda: self.WINDOWS, identity=self.ident, uia_elements=self.els, private_fn=lambda t, e: False)
        self.assertEqual([(t["hwnd"], t["text"]) for t in got], [(11, "Outlook - Meeting in 5 minutes")])

    def test_private_notifications_are_mentioned_not_read(self):
        got = O.visible_toasts(windows=lambda: self.WINDOWS, identity=self.ident, uia_elements=self.els, private_fn=lambda t, e: True)
        self.assertEqual((got[0]["text"], got[0]["private"]), ("", True))
        s = O.Snapshot(ts=1.0, window={"title": "x", "toasts": got}, elements=[])
        self.assertIn("Notification showing: from a private app (not read)", O.overview(s))

    def test_overview_line(self):
        s = O.Snapshot(ts=1.0, window={"title": "x", "toasts": [{"text": "Outlook - Meeting in 5 minutes"}]}, elements=[])
        self.assertEqual(O.overview(s)[0], "Notification showing: 'Outlook - Meeting in 5 minutes'")


class Popups(PMCase):
    """Blueprint 107: windows that appear after a UIA action are reported as menus / flyouts / dropdowns (pure diff on labelled
    sample snapshots); a reported window number can be targeted."""
    def test_new_popups_are_named(self):
        from pacman_ai.winapp import uia as U
        before = {1: ("Notepad", "notes.txt - Notepad")}
        after = {**before, 2: ("#32768", ""), 3: ("Xaml_WindowedPopupClass", "PopupHost"), 4: ("tooltips_class32", "tip")}
        found = {p["hwnd"]: p["kind"] for p in U.opened_popups(before, after)}
        self.assertEqual(found, {2: "menu", 3: "flyout"})

    def test_a_window_number_is_a_target(self):
        from pacman_ai.core import observe as O
        from pacman_ai.winapp import desktop_win
        with mock.patch.object(desktop_win, "window_exists", lambda h: h == 777):
            self.assertEqual(O.find_window("777"), 777)
            with self.assertRaises(RuntimeError):
                O.find_window("778")
