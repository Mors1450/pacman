"""A plan's own "idempotent: true" is a claim, not a fact. Pakman overrules it for desktop input and for anything with a real
side effect, so a step that MAY have happened (a timeout after a send, a restart mid-delete) is never repeated by itself.
MOCK tools (unit test only), from test_v90_operator_missions."""
from base import PMCase
from pacman_ai.ext.registry import Tool
from test_v90_operator_missions import CALLS, _count, add_test_tools


class PlanCantMakeEffectsRepeatable(PMCase):
    def setUp(self):
        super().setUp()
        CALLS.clear()

    def app(self):
        app = self.make_app()
        add_test_tools(app)
        app.opmissions.backoff_base = 0.01

        def flaky_send(to=""):
            n = _count("send:" + to)
            return (False, "connection timed out") if n == 1 else f"sent {n}"
        app.registry.register(Tool("t.flaky_send", "mock: an external send that times out once", {"to": "who"}, flaky_send, 2, "test"))

        def by_args(args):
            return (0, "read") if args.get("mode") == "read" else (2, "changes things")

        def flaky_mode(mode=""):
            n = _count("mode:" + mode)
            return (False, "connection timed out") if n == 1 else f"ok {n}"
        app.registry.register(Tool("t.flaky_mode", "mock: risk judged on the args", {"mode": "read|write"}, flaky_mode, by_args, "test"))
        return app

    def test_side_effect_marked_idempotent_is_not_repeated(self):
        app = self.app()
        mid = app.opmissions.create("send it", [{"tool": "t.flaky_send", "args": {"to": "dana"}, "idempotent": True, "max_retries": 3}],
                                    specialist="tester", interactive=False, start=True)
        self.assertEqual(app.opmissions.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")
        app.opmissions.approve(mid)                               # the user approved ONE send
        app.opmissions.wait(mid, 10)
        self.assertEqual(CALLS["send:dana"], 1)                   # timed out once: maybe sent, so never sent again by itself
        self.assertFalse(app.opmissions.get(mid)["steps"][0]["idempotent"])

    def test_low_risk_claim_still_stands(self):
        app = self.app()
        mid = app.opmissions.create("check", [{"tool": "t.flaky", "args": {"tag": "ok"}, "idempotent": True, "max_retries": 2}],
                                    specialist="tester", interactive=False, start=True)
        self.assertEqual(app.opmissions.wait(mid, 10), "completed")
        self.assertEqual(CALLS["flakyok"], 2)                     # risk 1, no known input: the plan's claim is kept

    def test_risk_is_judged_on_these_args(self):
        app = self.app()
        mid = app.opmissions.create("r", [{"tool": "t.flaky_mode", "args": {"mode": "read"}, "idempotent": True, "max_retries": 2}],
                                    specialist="tester", interactive=False, start=True)
        self.assertEqual(app.opmissions.wait(mid, 10), "completed")
        self.assertEqual(CALLS["mode:read"], 2)
        mid = app.opmissions.create("w", [{"tool": "t.flaky_mode", "args": {"mode": "write"}, "idempotent": True, "max_retries": 2}],
                                    specialist="tester", interactive=False, start=True)
        self.assertEqual(app.opmissions.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")
        app.opmissions.approve(mid)
        app.opmissions.wait(mid, 10)
        self.assertEqual(CALLS["mode:write"], 1)

    def test_click_claimed_idempotent_is_overruled(self):
        app = self.app()
        specs = app.opmissions._normalize([{"tool": "mouse.click", "args": {"x": 1, "y": 1}, "idempotent": True, "max_retries": 2},
                                           {"tool": "app.type", "args": {"text": "hi"}, "idempotent": True}], "operator")
        self.assertEqual([(s.idempotent, s.max_retries) for s in specs], [(False, 0), (False, 0)])

    def test_unknown_tool_claim_is_not_trusted(self):
        app = self.app()
        specs = app.opmissions._normalize([{"tool": "no.such_tool", "args": {}, "idempotent": True}], "operator")
        self.assertFalse(specs[0].idempotent)
