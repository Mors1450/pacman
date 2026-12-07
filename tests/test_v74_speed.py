"""v3.12 speed: the instant path, direct answers, embed cache, lean prompts, background reflection, prewarm, latency report."""
import threading
import time
import unittest

from base import PMCase, AlwaysYes  # noqa: F401
from pacman_ai.core import fastpath
from pacman_ai.core.latency import Latency


class FastPlan(unittest.TestCase):
    def intent(self, t):
        from pacman_ai.core import offline
        return offline.intent(t)

    def test_crisp_commands_skip_the_model(self):
        for q in ("what time is it", "what time is it?", "pause the music"):
            p = fastpath.plan(q, self.intent)
            self.assertIsNotNone(p, q)
            self.assertIn(p["tool"], fastpath.FAST_TOOLS)

    def test_risky_or_open_ended_requests_still_use_the_model(self):
        for q in ("run rm -rf /tmp/x", "research quantum computing", "write an email to bob",
                  "what time is it and then open firefox", "x" * 300):
            self.assertIsNone(fastpath.plan(q, self.intent), q)

    def test_parser_crash_is_not_fatal(self):
        def boom(_t):
            raise RuntimeError("bug")
        self.assertIsNone(fastpath.plan("what time is it", boom))

    def test_allowlist_has_nothing_dangerous(self):
        # v4.2.x: opening a public page in YOUR browser ("pull up nike shoes") is instant; driving a browser (click/type/forms) never is
        open_only = {"browser.pullup", "browser.search", "browser.google", "browser.open"}
        for t in fastpath.FAST_TOOLS:
            self.assertFalse(t.startswith(("terminal.", "fs.write", "mail.", "git.", "file.")), t)
            self.assertFalse(t.startswith("browser.") and t not in open_only, t)

    def test_direct_ok(self):
        self.assertTrue(fastpath.direct_ok("system.time", "3:00 PM", 1))
        self.assertFalse(fastpath.direct_ok("system.time", "3:00 PM", 2))          # only the first step
        self.assertFalse(fastpath.direct_ok("terminal.run", "ok", 1))
        self.assertFalse(fastpath.direct_ok("system.time", "x" * 5000, 1))
        self.assertFalse(fastpath.direct_ok("system.time", "  ", 1))


class Loop(PMCase):
    def fast_app(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        app.cfg.set("brain.direct_answer", True)
        return app

    def test_simple_command_makes_zero_model_calls(self):
        app = self.fast_app()
        b = self.script(app, [{"final": "should never be used"}])
        res = app.ask("what time is it", approver=AlwaysYes())
        self.assertTrue(res.ok)
        self.assertEqual(res.backend, "fast")
        self.assertEqual(b.seen, [])
        self.assertEqual(res.steps[0]["tool"], "system.time")
        self.assertLess(res.secs, 1.0)
        self.assertEqual(app.orchestrator.latency.rows()[-1]["path"], "fast")

    def test_fast_path_still_goes_through_the_guardian(self):
        app = self.fast_app()
        self.script(app, [{"final": "x"}])
        app.guardian.emergency_stop("test")
        res = app.ask("what time is it")
        self.assertNotEqual(res.backend, "fast")           # emergency stop wins: the normal path reports it
        self.assertIn("mergency", res.answer)

    def test_fast_path_can_be_turned_off(self):
        app = self.make_app()                               # base turns it off
        b = self.script(app, [{"final": "model said so"}])
        self.assertEqual(app.ask("what time is it").answer, "model said so")
        self.assertTrue(b.seen)

    def test_images_always_use_the_model(self):
        app = self.fast_app()
        b = self.script(app, [{"final": "a cat"}])
        import os, tempfile
        f = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        f.write(b"x")
        f.close()
        try:
            self.assertNotEqual(app.ask("what time is it", images=[f.name]).backend, "fast")
        finally:
            os.unlink(f.name)

    def test_direct_answer_skips_the_second_model_call(self):
        app = self.fast_app()
        app.cfg.set("brain.fast_path", False)               # force the model to choose the tool itself
        app.learning.reflect = lambda *a: []                 # isolate answer-model calls from background learning
        b = self.script(app, [{"tool": "system.time", "args": {}}, {"final": "never reached"}])
        res = app.ask("got the time on you?", approver=AlwaysYes())
        self.assertTrue(res.ok)
        self.assertNotEqual(res.answer, "never reached")
        self.assertEqual(len(b.seen), 1)

    def test_direct_answer_off_keeps_the_old_flow(self):
        app = self.fast_app()
        app.cfg.set("brain.fast_path", False)
        app.cfg.set("brain.direct_answer", False)
        self.script(app, [{"tool": "system.time", "args": {}}, {"final": "It is time."}])
        self.assertEqual(app.ask("got the time on you?", approver=AlwaysYes()).answer, "It is time.")

    def test_reflection_runs_in_the_background(self):
        app = self.make_app()
        app.cfg.set("learning.auto_reflect", True)
        gate = threading.Event()
        started = threading.Event()

        def slow_reflect(prompt, answer, steps):
            started.set()
            gate.wait(5)
            return []
        app.learning.reflect = slow_reflect
        self.script(app, [{"tool": "system.time", "args": {}}, {"tool": "system.info", "args": {}}, {"final": "done"}])
        t0 = time.time()
        res = app.ask("check the time and the system please", approver=AlwaysYes())
        self.assertLess(time.time() - t0, 2.0)               # not blocked by the (slow) reflection
        self.assertEqual(res.answer, "done")
        self.assertTrue(started.wait(2))
        gate.set()

    def test_one_step_requests_reflect_in_background(self):
        app = self.make_app()
        calls = []
        app.learning.reflect = lambda *a: calls.append(a)
        self.script(app, [{"tool": "system.time", "args": {}}, {"final": "ok"}])
        app.ask("time please", approver=AlwaysYes())
        for _ in range(20):
            if calls:
                break
            time.sleep(0.05)
        self.assertEqual(len(calls), 1)


class Prompts(PMCase):
    def test_tool_list_is_capped_but_keeps_tools_find(self):
        app = self.make_app()
        names = app.registry.relevant("open the file and search the web and read my mail and play music", 10, 16)
        self.assertLessEqual(len(names), 16)
        self.assertIn("tools.find", names)
        self.assertGreaterEqual(len(app.registry.relevant("anything")), 12)      # the default (no limit) is unchanged

    def test_system_prompt_is_smaller(self):
        app = self.make_app()
        system, _ = app.context.build("play some music", [])
        self.assertLess(len(system), 9600)

    def test_defaults(self):
        app = self.make_app()
        self.assertFalse(app.cfg.get("brain.auto_model"))
        self.assertEqual(app.cfg.get("brain.num_ctx"), 8192)
        self.assertTrue(app.cfg.get("brain.prewarm"))


class Embeds(PMCase):
    def test_same_text_is_embedded_once(self):
        app = self.make_app()

        class OB:
            n = 0

            def _models(self):
                return ["nomic-embed-text"]

            def embed(self, text):
                OB.n += 1
                return [0.1, 0.2]
        app.router.backends["ollama"] = OB()
        for _ in range(3):
            self.assertEqual(app._embed("what time is it"), [0.1, 0.2])
        self.assertEqual(OB.n, 1)
        app._embed("something else")
        self.assertEqual(OB.n, 2)

    def test_no_embedding_model_is_not_cached_as_a_hit(self):
        app = self.make_app()

        class OB:
            def _models(self):
                return []
        app.router.backends["ollama"] = OB()
        self.assertIsNone(app._embed("x"))
        self.assertIsNone(app._embed("x"))


class Prewarm(PMCase):
    def test_prewarm_loads_chat_and_embedding_models(self):
        import pacman_ai.core.brain as brain
        app = self.make_app()
        sent = []
        orig = brain._post
        brain._post = lambda url, payload, headers, timeout: (sent.append((url, payload)), {"embedding": [0.1]})[1]
        try:
            b = brain.OllamaBackend(app.cfg)
            b._cache = (9e18, ["llama3.1:8b", "nomic-embed-text"])
            b.prewarm()
        finally:
            brain._post = orig
        urls = [u for u, _ in sent]
        self.assertTrue(any(u.endswith("/api/generate") for u in urls))
        self.assertTrue(any(u.endswith("/api/embeddings") for u in urls))
        gen = next(p for u, p in sent if u.endswith("/api/generate"))
        self.assertEqual(gen["keep_alive"], "24h")
        self.assertEqual(gen["prompt"], "")

    def test_prewarm_without_ollama_is_silent(self):
        import pacman_ai.core.brain as brain
        app = self.make_app()
        b = brain.OllamaBackend(app.cfg)
        b._cache = (9e18, [])
        b.prewarm()

    def test_prewarm_can_be_disabled(self):
        app = self.make_app()
        app.cfg.set("brain.prewarm", False)
        called = []
        app.router.backends["ollama"] = type("B", (), {"prewarm": lambda s: called.append(1)})()
        app.prewarm()
        time.sleep(0.1)
        self.assertEqual(called, [])


class Report(PMCase):
    def test_summary_and_advice(self):
        lat = Latency()
        self.assertIn("No requests", lat.text())
        for _ in range(3):
            lat.add(path="model", total=90.0, build=0.1, llm=88.0, calls=3, slowest_call=60.0, prompt_chars=17000)
        lat.add(path="fast", total=0.02, calls=0)
        s = lat.summary()
        self.assertEqual(s["requests"], 4)
        self.assertEqual(s["paths"]["fast"]["n"], 1)
        txt = lat.text()
        self.assertIn("smaller model", txt)
        self.assertIn("cold model load", txt)
        self.assertIn("round-trips", txt)
        self.assertIn("Prompts are large", txt)

    def test_healthy_timings(self):
        lat = Latency()
        lat.add(path="fast", total=0.01, calls=0)
        self.assertIn("healthy", lat.text())

    def test_tool_and_voice_phrase(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        self.script(app, [{"final": "x"}])
        app.ask("what time is it")
        res = app.ask("why are you so slow")
        self.assertEqual(res.steps[0]["tool"], "speed.report")
        self.assertIn("requests", res.answer)


if __name__ == "__main__":
    unittest.main()
