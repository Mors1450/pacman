"""Hands off during missions (blueprint 111/121/122/123): a mission that clicks or types arms the takeover guard and shows the
'controlling the desktop' indicator; if YOU touch the mouse/keyboard it pauses before the next step; typing cut off half-way
becomes 'uncertain' (never re-typed blindly). The guard and the desktop tools are labelled FAKES (the real low-level hooks
need a person at a real PC - unproven on the user's PC); the runtime, journal, bus and audit are real."""
from base import PMCase
from pacman_ai.ext.registry import Tool


class FakeGuard:
    """FAKE winapp/takeover.Guard: records arm/disarm; `take` makes taken() report the user taking over."""
    def __init__(self):
        self.events, self.take = [], ""

    def arm(self):
        self.events.append("arm")
        return True

    def disarm(self):
        self.events.append("disarm")

    def taken(self):
        return self.take

    def supported(self):
        return True


class HandsOff(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.guard = FakeGuard()
        self.app.opmissions.takeover = self.guard
        self.typed = []

        def fake_type(text, window=""):
            self.typed.append(text)
            if self.guard.take:
                raise RuntimeError(f"stopped typing after 3 of {len(text)} characters: {self.guard.take}, so you have control")
            return f"typed {len(text)} characters"
        self.app.registry.register(Tool("app.type", "FAKE typing", {"text": "t", "window?": "w"}, fake_type, 0, "test"))
        self.app.registry.register(Tool("app.windows", "FAKE windows", {}, lambda: "Notepad", 0, "test"))

    def mission(self):
        return self.app.opmissions.create("write a note", [
            {"tool": "app.type", "args": {"text": "hello world"}},
            {"tool": "app.windows", "args": {}, "depends_on": [1]}], specialist="windows_operator", interactive=False, start=True)

    def test_guard_and_indicator_only_around_desktop_input(self):
        mid = self.mission()
        self.assertEqual(self.app.opmissions.wait(mid, 20), "completed")
        self.assertEqual(self.guard.events, ["arm", "disarm"])              # armed for the typing step only, not for the read
        evts = self.app.bus.recent(100, kinds=("screen_session",))
        self.assertEqual([e.get("active") for e in evts], [True, False])    # the app's 'controlling the desktop' indicator
        self.assertIn(f"Mission #{mid}: write a note", evts[0]["goal"])

    def test_you_take_over_mid_typing_the_mission_pauses_and_the_step_is_uncertain(self):
        self.guard.take = "you pressed a key"
        mid = self.mission()
        state = self.app.opmissions.wait(mid, 20, until={"paused", "completed", "failed", "blocked", "partial", "cancelled"})
        self.assertEqual(state, "paused")
        m = self.app.opmissions._m(mid)
        self.assertIn("you took over (you pressed a key)", m["note"])
        steps = self.app.opmissions._steps(mid)
        self.assertEqual([s["status"] for s in steps], ["uncertain", "pending"])   # nothing after it ran; typing not repeated
        self.assertEqual(self.typed, ["hello world"])
        self.assertIn("user_took_over", [j["event"] for j in self.app.opmissions.journal(mid)])
        self.assertTrue(any(e.get("kind") == "mission_takeover" for e in self.app.audit.tail(30)))

    def test_switched_off_in_settings_means_no_guard(self):
        self.app.cfg.set("screen_agent.pause_on_user_input", False)
        mid = self.mission()
        self.assertEqual(self.app.opmissions.wait(mid, 20), "completed")
        self.assertEqual(self.guard.events, [])
