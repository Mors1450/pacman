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
