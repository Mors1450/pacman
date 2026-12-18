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

    def test_parse_result_takes_the_json_line(self):
        self.assertEqual(U.parse_result('WARNING: noise\n{"ok": false, "code": "NOT_FOUND"}'), {"ok": False, "code": "NOT_FOUND"})
        with self.assertRaises(U.UiaError) as e:
            U.parse_result("", 1, "Exception calling FindAll")
        self.assertEqual(e.exception.code, "SCRIPT")

    def test_act_validates_before_running_anything(self):
        with self.assertRaises(ValueError):
            U.act("drag", {"aid": "x"})
        with self.assertRaises(ValueError):
            U.act("invoke", {"aid": "x"}, expect={"aid": "y", "prop": "colour", "equals": "red"})

    def test_parameters_travel_as_data(self):
        import base64
        import json
        hostile = "'; Remove-Item C:\\ -Recurse; '"
        b = U._params_b64({"sel": {"name": hostile}})
        self.assertNotIn("Remove-Item", b)
        self.assertEqual(json.loads(base64.b64decode(b))["sel"]["name"], hostile)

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

    def test_scopes(self):
        from pacman_ai.core import specialists as SP
        self.assertTrue(SP.get("verification_agent").allows("screen.observe"))
        self.assertFalse(SP.get("verification_agent").allows("ui.act"))          # the verifier only reads
        self.assertTrue(SP.get("windows_operator").allows("ui.act"))
        self.assertFalse(SP.get("research_agent").allows("ui.act"))
