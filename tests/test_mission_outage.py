"""Blueprint 184: a mission survives a network / AI-provider outage. A step whose request never got through (connection refused,
DNS failure, 429/503, model not running) waits as 'waiting_service' and is tried again by itself with backoff; after the limit it
fails as before. Timeouts are NOT waited on (the service may have acted). Emergency Stop cancels waiting missions.
Real runtime, registry, Guardian and scopes; the tools and the agent's model answer are labelled FAKES; the clock is controlled."""
from base import PMCase
from test_v90_operator_missions import add_test_tools
from pacman_ai.core.actions import unreached
from pacman_ai.core.orchestrator import RunResult
from pacman_ai.ext.registry import Tool


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class MissionOutage(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        add_test_tools(self.app)
        self.rt = self.app.opmissions
        self.rt.backoff_base = 0.01
        self.clock = Clock()
        self.rt.now = self.clock
        self.calls = []
        self.down = True

        def send(to):                                     # FAKE non-idempotent send: refused while the network is down
            self.calls.append(to)
            if self.down:
                raise ConnectionRefusedError("[WinError 10061] No connection could be made because the target machine actively refused it")
            return f"sent to {to}"
        self.app.registry.register(Tool("t.send", "FAKE send", {"to": "target"}, send, 1, "test"))

    def mission(self, tool="t.send"):
        return self.rt.create("send the report", [{"tool": tool, "args": {"to": "team"}, "idempotent": False}],
                              specialist="tester", interactive=False, start=True)

    def test_waits_then_carries_on_by_itself_when_the_service_is_back(self):
        mid = self.mission()
        self.assertEqual(self.rt.wait(mid, 20), "blocked")
        step = self.rt.get(mid)["steps"][0]
        self.assertEqual(step["status"], "waiting_service")
        self.assertIn("waiting for a service", self.rt._report(mid))
        self.assertEqual(self.rt.outage_tick(), 0)                       # not yet: first retry is 30 s later
        self.clock.t += 31
        self.down = False
        self.assertEqual(self.rt.outage_tick(), 1)
        self.assertEqual(self.rt.wait(mid, 20), "completed")
        self.assertEqual(self.calls, ["team", "team"])                   # tried once more, not hammered
        ev = [j["event"] for j in self.rt.journal(mid)]
        self.assertIn("waiting_service", ev)
        self.assertIn("service_retry", ev)

    def test_backoff_grows_and_it_gives_up_after_the_limit(self):
        self.app.cfg.set("missions.outage_wait_minutes", 2)
        mid = self.mission()
        self.rt.wait(mid, 20)
        self.clock.t += 31
        self.rt.outage_tick()
        self.assertEqual(self.rt.wait(mid, 20), "blocked")               # still down: waits again, next try 60 s later
        self.clock.t += 31
        self.assertEqual(self.rt.outage_tick(), 0)
        self.clock.t += 100                                                # past the 2-minute limit
        self.assertEqual(self.rt.outage_tick(), 1)
        self.assertEqual(self.rt.wait(mid, 20), "failed")
        self.assertIn("still unreachable", self.rt.get(mid)["steps"][0]["error"])
        self.assertEqual(len(self.calls), 2)

    def test_a_timeout_is_not_waited_on(self):
        def slow_send(to):                                 # FAKE: the request may have arrived before the answer was lost
            self.calls.append(to)
            raise TimeoutError("timed out waiting for the server's reply")
        self.app.registry.register(Tool("t.send2", "FAKE send", {"to": "target"}, slow_send, 1, "test"))
        mid = self.mission("t.send2")
        self.assertEqual(self.rt.wait(mid, 20), "failed")
        self.assertEqual(self.calls, ["team"])

    def test_emergency_stop_cancels_a_waiting_mission(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        self.rt.cancel_all("emergency stop: test")
        self.assertEqual(self.rt.get(mid)["status"], "cancelled")
        self.assertEqual(self.rt.get(mid)["steps"][0]["status"], "cancelled")
        self.clock.t += 400
        self.down = False
        self.assertEqual(self.rt.outage_tick(), 0)
        self.assertEqual(self.calls, ["team"])

    def test_resume_tries_again_now(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        self.down = False
        self.rt.start(mid)
        self.assertEqual(self.rt.wait(mid, 20), "completed")

    def test_an_agent_whose_model_was_unreachable_waits_only_if_it_did_nothing(self):
        down = RunResult("your local AI model isn't responding. Check that your selected local provider is running and configured, then try again", ok=False)
        answers = [down, down, RunResult("Found 3 results.", ok=True)]     # the step's own quick retry sees the outage too
        self.rt.orch.run = lambda *a, **k: answers.pop(0)                 # FAKE model answers (outage, then a real reply)
        mid = self.rt.create("look into it", [{"task": "look up the python release notes", "specialist": "research_agent"}],
                             specialist="research_agent", interactive=False, start=True)
        self.assertEqual(self.rt.wait(mid, 20), "blocked")
        self.clock.t += 31
        self.rt.outage_tick()
        self.assertEqual(self.rt.wait(mid, 20), "completed")

        self.rt.orch.run = lambda *a, **k: RunResult("your local AI model isn't responding. Check that your selected local provider is running and configured, then try again",
                                                     ok=False, steps=[{"tool": "web.search"}])     # it had already acted
        mid2 = self.rt.create("look into it again", [{"task": "look up the python release notes", "specialist": "research_agent"}],
                              specialist="research_agent", interactive=False, start=True)
        self.assertEqual(self.rt.wait(mid2, 20), "failed")


class Unreached(PMCase):
    def test_only_errors_that_never_got_through(self):
        for msg in ("[WinError 10061] actively refused", "getaddrinfo failed", "HTTP 503 Service Unavailable", "429 Too Many Requests",
                    "your local AI model isn't responding. Check that your selected local provider is running"):
            self.assertTrue(unreached(msg), msg)
        for msg in ("timed out", "HTTP 504 Gateway Timeout", "502 Bad Gateway", "file not found", "Connection reset by peer"):
            self.assertFalse(unreached(msg), msg)


class WaitingStatesExplainThemselves(MissionOutage):
    def test_waiting_and_question_steps_carry_recovery_advice(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        rec = self.rt.get(mid)["steps"][0]["recovery"]
        self.assertTrue(rec["safe_to_retry"])
        self.assertIn("tries again by itself", rec["next_step"])
