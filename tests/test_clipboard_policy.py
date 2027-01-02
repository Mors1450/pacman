"""Blueprint 109: an explicit privacy policy for reading the clipboard - allow, ask each time, or never - on top of
privacy mode (which turns clipboard capture off entirely). MOCK clipboard (labelled)."""
from unittest import mock

from base import AlwaysYes, PMCase


class Policy(PMCase):
    def test_allow_ask_never(self):
        app = self.make_app()
        t = app.registry.get("clipboard.get")
        from pacman_ai.computer import clipboard
        with mock.patch.object(clipboard, "get", return_value="copied words"):
            self.assertEqual(t.risk({})[0], 1)                         # default: allowed, as before
            self.assertEqual(t.fn(), "copied words")
            app.cfg.set("privacy.clipboard_read", "ask")
            self.assertEqual(t.risk({})[0], 3)                         # asks under every autonomy setting
            d = app.guardian.check(t, {}, False)
            self.assertEqual(d.verdict, "ask")
            app.cfg.set("privacy.clipboard_read", "never")
            self.assertIn("never reads the clipboard", t.fn())
            app.cfg.set("privacy.clipboard_read", "nonsense")
            self.assertEqual(t.risk({})[0], 3)                         # unknown value: the careful reading

    def test_privacy_mode_still_wins(self):
        app = self.make_app()
        app.cfg.set("privacy.mode", True)
        from pacman_ai.ext.registry import CallContext
        r = app.registry.call("clipboard.get", {}, CallContext(approver=AlwaysYes(), source="user"))
        self.assertFalse(r.ok)
        self.assertIn("Privacy mode is on", r.output)

    def test_setting_is_on_the_settings_page(self):
        from pacman_ai.winapp import gui
        self.assertEqual(gui.SETTINGS["privacy.clipboard_read"], ("enum", ("allow", "ask", "never")))
