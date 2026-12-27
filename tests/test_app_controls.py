"""App-specific control memory: a UI action that worked by NAME teaches Pakman where that control is in that program; when
the name alone later finds nothing or several controls, the remembered control is tried - still acted on through UIA and
checked. Never values, never a replay. MOCK UIA (labelled)."""
from unittest import mock

from base import PMCase

from pacman_ai.winapp import uia


class Memory(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.t = self.app.registry.get("ui.act")
        self.calls = []

    def run_act(self, behaviour, **kw):
        def act(action, sel, hwnd, **k):
            self.calls.append(dict(sel))
            return behaviour(sel)
        with mock.patch.object(uia, "act", side_effect=act), \
             mock.patch("pacman_ai.winapp.desktop_win._proc_name", return_value="notepad.exe"), \
             mock.patch("pacman_ai.winapp.desktop_win.window_pid", side_effect=OSError("no win32")), \
             mock.patch("pacman_ai.core.observe.observed_element", return_value=None), \
             mock.patch("pacman_ai.core.observe.observe", return_value=None), \
             mock.patch("pacman_ai.core.observe.foreground_hwnd", return_value=11):
            return self.t.fn("invoke", **kw)

    def test_learn_then_use_when_the_name_stops_working(self):
        ok = {"ok": True, "how": "InvokePattern", "before": {"aid": "1", "name": "Save"}, "after": {"aid": "1", "name": "Save"}}
        self.run_act(lambda sel: ok, name="Save", role="button")
        self.assertEqual(self.app.app_controls.recall("notepad.exe", "save", "Button")["aid"], "1")

        def renamed(sel):                                  # the label changed: by name nothing is found, by its id it still works
            if sel.get("aid") == "1":
                return ok
            raise uia.UiaError("NOT_FOUND", "no control named that", {})
        out = self.run_act(renamed, name="Save", role="button")
        self.assertIn("used the control that worked for those words in notepad.exe before (#1)", out)
        self.assertEqual(self.calls[-1], {"aid": "1", "type": "Button"})
        self.assertIn("'save' -> #1 (Button)", self.app.app_controls.describe())
        self.assertEqual(self.app.app_controls.forget("notepad.exe"), 1)

    def test_nothing_learned_means_the_error_stands(self):
        def missing(sel):
            raise uia.UiaError("NOT_FOUND", "no control named that", {})
        with self.assertRaises(RuntimeError) as e:
            self.run_act(missing, name="Frobnicate")
        self.assertIn("NOT_FOUND", str(e.exception))
        self.assertEqual(len(self.calls), 1)                 # no guess: nothing else was tried

    def test_other_errors_are_never_retried(self):
        ok = {"ok": True, "how": "InvokePattern", "before": {"aid": "1", "name": "Save"}}
        self.run_act(lambda sel: ok, name="Save")

        def disabled(sel):
            raise uia.UiaError("DISABLED", "the control is disabled", {})
        with self.assertRaises(RuntimeError):
            self.run_act(disabled, name="Save")
        self.assertEqual(self.calls[-1], {"name": "Save"})    # a disabled control isn't swapped for another one

    def test_by_id_isnt_learned_and_no_values_kept(self):
        ok = {"ok": True, "how": "ValuePattern", "before": {"aid": "15", "name": "Text editor"}}
        with mock.patch.object(uia, "act", return_value=ok), \
             mock.patch("pacman_ai.winapp.desktop_win._proc_name", return_value="notepad.exe"), \
             mock.patch("pacman_ai.winapp.desktop_win.window_pid", side_effect=OSError("x")), \
             mock.patch("pacman_ai.core.observe.observed_element", return_value=None), \
             mock.patch("pacman_ai.core.observe.observe", return_value=None), \
             mock.patch("pacman_ai.core.observe.foreground_hwnd", return_value=11):
            self.t.fn("set_value", automation_id="15", value="my secret note")
            self.t.fn("set_value", name="Text editor", value="my secret note")
        rows = self.app.app_controls.listing()
        self.assertEqual(len(rows), 1)
        self.assertNotIn("my secret note", str(rows))

    def test_tools(self):
        self.assertEqual(self.app.registry.get("app.learned_controls").risk, 0)
        self.assertIn("haven't learned", self.app.registry.get("app.learned_controls").fn())
