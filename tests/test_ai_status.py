"""Questions about Pakman itself. Measured before: 'run a self test' ran the TERMINAL command 'a self test'; 'switch to the cloud
model' focused a window called 'cloud model'; 'what model are you using' / 'how much have you cost me' weren't understood.
Real config, usage store, registry and parser."""
from base import PMCase
from pacman_ai.core import offline, orchestrator


class AiStatus(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def test_status_says_mode_model_paid_calls_and_spend(self):
        out = self.app.registry.get("ai.status").fn()
        self.assertIn("AI mode:", out)
        self.assertIn("Paid cloud calls: off", out)
        self.assertIn("today", out)

    def test_cloud_needs_your_own_words_asks_first_and_never_enables_paid_calls(self):
        t = self.app.registry.get("ai.mode")
        self.assertEqual(t.risk({"mode": "cloud"})[0], 3)
        orchestrator._set_turn("what's the weather", "user")
        self.assertIn("only switch to cloud AI when you ask", t.fn("cloud"))
        self.assertNotEqual(self.app.cfg.get("brain.mode"), "cloud")
        orchestrator._set_turn("switch to the cloud model", "user")
        out = t.fn("cloud")
        self.assertIn("Paid cloud calls are still OFF", out)
        self.assertEqual(self.app.cfg.get("brain.mode"), "cloud")
        self.assertFalse(self.app.cfg.get("brain.allow_paid_calls"))
        self.assertEqual(t.risk({"mode": "local"})[0], 1)
        self.assertEqual(t.fn("local"), "AI mode is now local.")              # local is always allowed

    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("run a self test")["tool"], "selftest.run")
        self.assertIsNone(i("run the backup"))                                  # a request, never a command line
        self.assertEqual(i("run ipconfig")["args"], {"command": "ipconfig"})
        self.assertEqual(i("close pakman")["tool"], "pacman.quit")
        for q in ("what model are you using", "what version are you", "how much have you cost me"):
            self.assertEqual(i(q)["tool"], "ai.status", q)
        self.assertEqual(i("switch to the cloud model")["args"], {"mode": "cloud"})
        from pacman_ai.core.director import role_for_tool
        self.assertIsNone(role_for_tool("ai.mode"))                             # no agent can switch it


class Profile(PMCase):
    def test_name_address_language_reach_the_prompt(self):
        app = self.make_app()
        set_ = app.registry.get("profile.set").fn
        set_(name="Sam")
        set_(address="boss")
        set_(language="french")
        from pacman_ai.core.context import _address
        hint = _address(app.cfg)
        self.assertIn('called "boss"', hint)
        self.assertIn("Always reply in French", hint)
        self.assertEqual(app.cfg.get("user_name"), "Sam")
        set_(language="english")
        self.assertNotIn("reply in", _address(app.cfg))

    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("my name is sam")["args"], {"name": "Sam"})
        self.assertEqual(i("call me boss")["args"], {"address": "boss"})
        for q in ("call me back", "call me later", "call me tomorrow at 5"):
            self.assertNotEqual((i(q) or {}).get("tool"), "profile.set", q)       # not a name
        self.assertEqual(i("reply in french")["args"], {"language": "french"})
