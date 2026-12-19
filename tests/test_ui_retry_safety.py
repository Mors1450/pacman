"""Blueprint 113: desktop actions are retried only when that is safe.

* A click, keypress, drag or UIA invoke/toggle is NEVER treated as safe to repeat, even if a plan says so.
* Reading the screen, focusing, selecting or setting a field to a value is (one bounded retry for transient errors).
* A desktop action that failed BEFORE acting - its window or control was not there yet (NOT_FOUND / NO_WINDOW / ...) - is
  looked for again a few times, even for a click, because nothing reached Windows.
* A failure AFTER acting (e.g. 'NOT VERIFIED') is never repeated.
The ui.act tool here is a MOCK registered over the real one (unit test only); the real ui.act is exercised on CI-Windows."""
import unittest

from base import PMCase
from pacman_ai.core import specialists as SP
from pacman_ai.core.actions import ActionSpec, not_started, ui_idempotent
from pacman_ai.ext.registry import Tool

UI_TESTER = SP.Specialist("uitester", "UI test agent", "unit tests only", "SPECIALIST: UI TEST AGENT.", ("ui.*", "mouse.*"),
                          SP.Budget(12, 20, 120), role="windows_operator")


class Classification(unittest.TestCase):
    def test_input_is_never_safe_to_repeat(self):
        for tool, args in (("mouse.click", {"x": 1, "y": 2}), ("app.type", {"text": "hi"}), ("ui.invoke", {"name": "OK"}),
                           ("ui.act", {"action": "invoke"}), ("ui.act", {"action": "toggle"}), ("mouse.drag", {})):
            self.assertIs(ui_idempotent(tool, args), False, tool)
            self.assertFalse(ActionSpec(tool=tool, args=args, idempotent=True, max_retries=3).idempotent, tool)   # plan overruled
            self.assertEqual(ActionSpec(tool=tool, args=args, idempotent=True, max_retries=3).max_retries, 0)

    def test_reads_and_same_twice_actions_are_safe(self):
        for tool, args in (("screen.observe", {}), ("screen.where", {"goal": "save"}), ("ui.act", {"action": "set_value"}),
                           ("ui.act", {"action": "focus"}), ("ui.act", {"action": "select"})):
            self.assertIs(ui_idempotent(tool, args), True, (tool, args))
        self.assertIsNone(ui_idempotent("fs.write", {}))                   # not a desktop action: the plan decides (default no)

    def test_not_started_means_the_target_was_not_resolved(self):
        self.assertTrue(not_started("ui.act", "NOT_FOUND: no matching control in that window"))
        self.assertTrue(not_started("ui.act", "RuntimeError: NO_WINDOW: that window is gone (or there is no window in front)"))
        self.assertTrue(not_started("app.type", "no open window titled like 'Untitled - Notepad'"))
        self.assertFalse(not_started("ui.act", "invoke on 'pmCount' via InvokePattern; NOT VERIFIED: expected state not seen"))
        self.assertFalse(not_started("ui.act", "AMBIGUOUS: more than one control matches"))          # needs a decision, not a wait
        self.assertFalse(not_started("mouse.click", "NOT_FOUND: whatever"))                          # coordinates: no target to resolve
        self.assertFalse(not_started("fs.write", "no open window titled like x"))


class InAMission(PMCase):
    def setUp(self):
        super().setUp()
        SP.SPECIALISTS["uitester"] = UI_TESTER
        self.calls = []
        self.app_ = self.make_app()
        self.app_.opmissions.backoff_base = 0.01

    def tearDown(self):
        SP.SPECIALISTS.pop("uitester", None)
        super().tearDown()

    def fake_ui_act(self, outcomes):
        """MOCK ui.act: returns/raises the scripted outcomes in order (the last one repeats)."""
        def act(action, automation_id="", name="", role="", window="", value="", **_kw):
            self.calls.append(action)
            out = outcomes[min(len(self.calls) - 1, len(outcomes) - 1)]
            if out.startswith("!"):
                raise RuntimeError(out[1:])
            return out
        self.app_.registry.register(Tool("ui.act", "mock ui.act", {"action": "a", "automation_id?": "id", "name?": "n", "window?": "w",
                                                                  "value?": "v"}, act, 1, "test"))

    def run_mission(self, step):
        m = self.app_.opmissions
        mid = m.create("ui", [step], specialist="uitester", interactive=False, start=True)
        return m.wait(mid, 20), m.journal(mid)

    def test_a_click_whose_button_appears_late_is_looked_for_again_then_done_once(self):
        self.fake_ui_act(["!NOT_FOUND: no matching control in that window", "!NOT_FOUND: no matching control in that window",
                          "invoke on 'pmSave' via InvokePattern; after: name=Saved"])
        state, journal = self.run_mission({"tool": "ui.act", "args": {"action": "invoke", "automation_id": "pmSave"}, "idempotent": True})
        self.assertEqual(state, "completed")
        self.assertEqual(self.calls, ["invoke"] * 3)                       # 2 lookups that did nothing + 1 real press
        self.assertTrue(any("nothing was done" in str(j) for j in journal))

    def test_a_click_that_ran_but_was_not_verified_is_never_repeated(self):
        self.fake_ui_act(["!invoke on 'pmSave' via InvokePattern; NOT VERIFIED: expected state not seen (saw 'x')"])
        state, _ = self.run_mission({"tool": "ui.act", "args": {"action": "invoke", "automation_id": "pmSave"}, "idempotent": True,
                                     "max_retries": 3})
        self.assertEqual(state, "failed")
        self.assertEqual(self.calls, ["invoke"])

    def test_waiting_for_a_missing_target_is_bounded(self):
        self.fake_ui_act(["!NO_WINDOW: that window is gone (or there is no window in front)"])
        state, _ = self.run_mission({"tool": "ui.act", "args": {"action": "invoke", "automation_id": "x"}})
        self.assertEqual(state, "failed")
        self.assertEqual(len(self.calls), 4)                               # first try + 3 waits, then an honest failure

    def test_setting_a_field_gets_one_safe_retry_by_default(self):
        self.fake_ui_act(["!UI Automation didn't answer: connection timed out", "set_value on 'pmText' via ValuePattern; after: value=hi"])
        state, _ = self.run_mission({"tool": "ui.act", "args": {"action": "set_value", "automation_id": "pmText", "value": "hi"}})
        self.assertEqual(state, "completed")
        self.assertEqual(self.calls, ["set_value", "set_value"])


if __name__ == "__main__":
    unittest.main()
