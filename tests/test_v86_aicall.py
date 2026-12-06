"""AI phone calls for the user (Bland AI). Uses a FAKE calling service (labelled mock): no real call is placed in tests."""
import io
import json
import time

from base import PMCase, AlwaysYes


class FakeBland:
    def __init__(self):
        self.sent, self.polls = [], 0

    def __call__(self, req, timeout=30):
        body = json.loads(req.data.decode()) if req.data else None
        self.auth = req.get_header("Authorization")
        if req.get_method() == "POST":
            self.sent.append(body)
            out = {"status": "success", "call_id": "abc-123"}
        else:
            self.polls += 1
            out = {"completed": self.polls >= 2, "call_length": 1.4, "price": 0.13, "answered_by": "human",
                   "transcripts": [{"user": "assistant", "text": "Hi, I'm an AI assistant calling for Caleb."}, {"user": "user", "text": "7 is booked, 8 works."},
                                   {"user": "agent-action", "text": "(ignored)"}],
                   "summary": "Booked a table for three at 8pm tonight under Caleb."}
        return _Resp(json.dumps(out).encode())


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class T(PMCase):
    def _app(self):
        from pacman_ai.intel.aicall import AICaller
        app = self.make_app()
        app.cfg.set("user_name", "Caleb")
        app.vault.init("master-password-1")
        fake = FakeBland()
        app.aicall = AICaller(app, opener=fake)
        app.aicall.poll_secs = 0.05
        return app, fake

    def test_numbers(self):
        from pacman_ai.intel.aicall import normalize_number
        self.assertEqual(normalize_number("416 555 0100"), "+14165550100")
        self.assertEqual(normalize_number("+44 20 7946 0958"), "+442079460958")
        for bad in ("911", "+1 900 555 1234", "12", "call them"):
            with self.assertRaises(ValueError):
                normalize_number(bad)

    def test_not_set_up_says_how(self):
        from pacman_ai.intel.aicall import AICaller
        app = self.make_app()
        self.assertIn("aren't set up", AICaller(app).place("4165550100", "book a table"))

    def test_call_asks_first_discloses_ai_and_reports_back(self):
        app, fake = self._app()
        app.aicall.setup("sk-test-0123456789abcdef")
        from pacman_ai.ext.registry import CallContext
        from pacman_ai.security.approvals import DenyApprover
        r = app.registry.call("calls.ai_call", {"number": "416 555 0100", "goal": "book a table for three at 7pm tonight"}, CallContext(DenyApprover(), "user"))
        self.assertFalse(r.ok)
        self.assertEqual(fake.sent, [])                                          # declined -> no call
        done = []
        app.bus.subscribe(lambda ev: done.append(ev) if ev.get("kind") == "background_done" else None)
        r = app.registry.call("calls.ai_call", {"number": "416 555 0100", "goal": "book a table for three at 7pm tonight"}, CallContext(AlwaysYes(), "user"))
        self.assertTrue(r.ok, r.output)
        self.assertEqual(fake.sent[0]["phone_number"], "+14165550100")
        self.assertIn("AI assistant", fake.sent[0]["task"])
        self.assertIn("Caleb", fake.sent[0]["task"])
        self.assertIn("Never give payment", fake.sent[0]["task"])
        self.assertEqual(fake.auth, "sk-test-0123456789abcdef")
        end = time.time() + 5
        while not done and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(done)
        self.assertEqual(done[0]["status"], "done")
        self.assertIn("8pm", done[0]["result"])
        self.assertIn("Them: 7 is booked", done[0]["result"])
        self.assertNotIn("ignored", done[0]["result"])
        self.assertIn("Booked a table", app.registry.call("calls.result", {"id": "1"}, CallContext(AlwaysYes(), "user")).output)

    def test_hourly_limit(self):
        app, fake = self._app()
        app.aicall.setup("sk-test-0123456789abcdef")
        app.aicall.poll_secs = 3600
        for _ in range(3):
            app.aicall.place("4165550100", "ask what time they open")
        with self.assertRaises(ValueError):
            app.aicall.place("4165550100", "ask what time they open")

    def test_live_call_shows_on_the_pakman_screen(self):
        import types as _ty
        from pacman_ai.winapp.gui import GuiApi
        app, fake = self._app()
        app.aicall.setup("sk-test-0123456789abcdef")
        app.aicall.poll_secs = 3600                       # we poll by hand below
        app.aicall.place("4165550100", "(calling Luigi's) book a table for three at 7")
        hud = _ty.SimpleNamespace(state=lambda: {"approvals": [], "brain": {}, "estop": False, "tasks": [], "alerts": [], "system": {}, "memories": 0})
        g = GuiApi(app, hud, on_quit=lambda: None)
        self.assertEqual(g.state()["call"]["who"], "Luigi's")
        app.aicall.check(1)                               # first poll: still on the call, transcript so far
        live = app.aicall.live_state()
        self.assertIn("Them: 7 is booked, 8 works.", live["lines"])
