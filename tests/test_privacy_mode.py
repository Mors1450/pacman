"""Blueprint B: one privacy switch that turns off screen, microphone, camera and clipboard capture for EVERY caller (chat, agents,
missions), enforced in the tool registry. On is always allowed; off only from the user's own words. Real registry, Guardian,
config, audit; the capture tools are labelled FAKES so nothing really captures in CI."""
from base import PMCase
from pacman_ai.core import offline, orchestrator
from pacman_ai.ext.registry import Tool, privacy_blocked


class PrivacyMode(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.shots = []
        self.app.registry.register(Tool("screen.capture", "FAKE capture", {}, lambda: self.shots.append(1) or "shot.png", 0, "test"))
        self.app.registry.register(Tool("clipboard.get", "FAKE clipboard", {}, lambda: self.shots.append(2) or "secret", 0, "test"))
        self.toggle = self.app.registry.get("privacy.mode").fn

    def test_on_blocks_capture_for_every_caller_and_logs_it(self):
        self.assertTrue(self.app.registry.call("screen.capture", {}).ok)
        self.assertIn("Privacy mode is ON", self.toggle("true"))
        for tool in ("screen.capture", "clipboard.get"):
            r = self.app.registry.call(tool, {})
            self.assertFalse(r.ok)
            self.assertTrue(r.denied)
            self.assertIn("Privacy mode is on", r.output)
        self.assertEqual(self.shots, [1])                                   # nothing captured after it went on
        self.assertTrue(any(e["kind"] == "tool_blocked_privacy" for e in self.app.audit.tail(10)))
        self.assertTrue(self.app.registry.call("system.time", {}).ok)        # everything else still works

    def test_microphone_stays_off(self):
        self.toggle("true")
        self.assertIn("microphone stays off", self.app.start_voice())

    def test_a_model_cannot_turn_it_off(self):
        self.toggle("true")
        orchestrator._set_turn("what's the weather", "user")
        self.assertIn("only turn privacy mode off when you ask", self.toggle("false"))
        self.assertTrue(self.app.cfg.get("privacy.mode"))
        orchestrator._set_turn("turn off privacy mode", "user")
        self.assertIn("Privacy mode is off", self.toggle("false"))
        self.assertTrue(self.app.registry.call("screen.capture", {}).ok)

    def test_blocked_list_and_routes(self):
        for t in ("screen.capture", "vision.look", "camera.snap", "clipboard.get", "lecture.start", "eyes.get"):
            self.assertTrue(privacy_blocked(t), t)
        for t in ("clipboard.set", "camera.list", "system.time", "app.open"):
            self.assertFalse(privacy_blocked(t), t)
        self.assertEqual(offline.intent("turn on privacy mode"), {"tool": "privacy.mode", "args": {"on": "true"}})
        self.assertEqual(offline.intent("turn off privacy mode")["args"], {"on": "false"})
        from pacman_ai.core.director import role_for_tool
        self.assertIsNone(role_for_tool("privacy.mode"))                     # no agent can switch it
