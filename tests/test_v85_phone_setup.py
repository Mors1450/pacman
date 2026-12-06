"""Phone setup from the app (free Telegram bot): token to Vault, pairing code, test push, daily briefing. Unit tests use a FAKE Telegram API."""
import time
from base import PMCase


TOK = "123456789:" + "A" * 30


class T(PMCase):
    def _app(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.vault.init("master-password-1")
        sent = []
        def fake(method, params, timeout=35):
            if method == "sendMessage":
                sent.append(params["text"])
            return {"ok": True, "result": []}
        app.phone._call = fake
        app.phone._thread = object()          # don't start a real polling thread
        return app, GuiApi(app, __import__("types").SimpleNamespace(), on_quit=lambda: None), sent

    def test_bad_token_rejected(self):
        app, g, _ = self._app()
        with self.assertRaises(ValueError):
            g.phone_action({"action": "set_token", "token": "nope"})

    def test_token_pair_and_push(self):
        app, g, sent = self._app()
        r = g.phone_action({"action": "set_token", "token": TOK})
        self.assertTrue(r["configured"])
        self.assertEqual(r["paired"], 0)
        with self.assertRaises(ValueError):
            g.phone_action({"action": "test"})
        code = g.phone_action({"action": "pair"})["code"]
        self.assertTrue(code)
        app.cfg.set("phone.chat_ids", [42])
        self.assertTrue(g.phone_action({"action": "test"})["ok"])
        self.assertIn("connected", sent[-1])

    def test_daily_briefing_once(self):
        app, g, sent = self._app()
        g.phone_action({"action": "set_token", "token": TOK})
        app.cfg.set("phone.chat_ids", [42])
        g.phone_action({"action": "settings", "briefing_time": "08:00"})
        morning = time.mktime((2026, 3, 10, 9, 0, 0, 0, 0, -1))
        early = time.mktime((2026, 3, 10, 7, 0, 0, 0, 0, -1))
        self.assertFalse(app.phone.maybe_daily_briefing(early))
        self.assertTrue(app.phone.maybe_daily_briefing(morning))
        self.assertFalse(app.phone.maybe_daily_briefing(morning + 60))
        self.assertIn("briefing", sent[-1].lower())
        with self.assertRaises(ValueError):
            g.phone_action({"action": "settings", "briefing_time": "25:99"})
