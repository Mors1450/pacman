"""v3.15.1: "hello" must not take twenty seconds. Instant small talk, small prompts for plain questions, a small fast model for plain chat."""
import unittest

from base import PMCase, AlwaysYes
from pacman_ai.core.brain import OllamaBackend
from pacman_ai.core.smalltalk import SmallTalk


class Cfg(dict):
    def get(self, k, d=None):
        return dict.get(self, k, d)


class Talk(unittest.TestCase):
    def setUp(self):
        self.s = SmallTalk(Cfg())

    def test_greetings_and_manners_are_answered(self):
        for t in ("hello", "Hey PacMan", "hi there", "yo", "hello pacman", "thanks", "thank you so much", "cheers", "how are you", "how's it going",
                  "what's up", "who are you", "what's your name", "are you there", "can you hear me", "tell me a joke", "goodbye",
                  "see you later", "good job", "sorry", "good afternoon", "what can you do"):
            r = self.s.reply(t)
            self.assertTrue(r, t)
            self.assertNotIn("language model", r)
            self.assertNotIn("offline", r.lower())

    def test_capability_answer_uses_only_registered_tools(self):
        class Registry:
            def names(self):
                return ["app.open", "code.build", "memory.search"]

        answer = SmallTalk(Cfg(), Registry()).reply("what can you do")
        self.assertIn("Desktop", answer)
        self.assertIn("Coding", answer)
        self.assertIn("Memory", answer)
        self.assertNotIn("Calls", answer)
        self.assertNotIn("Telegram", answer)
        self.assertIn("registered tools", answer)

    def test_only_whole_utterances_count(self):
        for t in ("hello can you open firefox", "thanks for opening it", "ok", "yes", "no", "open firefox", "how are you going to fix this bug", "tell me a joke about my boss and also email him",
                  "good morning", "good night", "", "hello " * 20):
            self.assertIsNone(self.s.reply(t), t)

    def test_varied_never_twice_in_a_row_and_jokes_dont_repeat_until_exhausted(self):
        seen = [self.s.reply("hello") for _ in range(12)]
        self.assertTrue(all(a != b for a, b in zip(seen, seen[1:])))
        jokes = [self.s.reply("tell me a joke") for _ in range(12)]
        self.assertEqual(len(set(jokes)), 12)

    def test_follows_your_sliders(self):
        casual = SmallTalk(Cfg({"style.formality": 1, "persona.address": "boss"}))
        self.assertTrue(any("boss" in casual.reply("hello") for _ in range(12)))   # used now and then, not in every reply
        self.assertIn(casual.reply("thanks"), ("No problem.", "Anytime.", "Happy to help.", "You got it.", "Glad it helped."))
        brief = SmallTalk(Cfg({"style.verbosity": 1}))
        self.assertLess(len(brief.reply("how are you")), 30)
        off = SmallTalk(Cfg({"brain.smalltalk": False}))
        self.assertIsNone(off.reply("hello"))


class Instant(PMCase):
    def test_hello_never_reaches_the_model(self):
        app = self.make_app()
        app.cfg.set("brain.smalltalk", True)
        b = self.script(app, [{"final": "the model must not be used"}])
        for t in ("hello", "thanks", "how are you", "who are you", "tell me a joke"):
            res = app.ask(t, source="voice", approver=AlwaysYes())
            self.assertTrue(res.ok)
            self.assertLess(res.secs, 0.5, t)
            self.assertNotEqual(res.answer, "the model must not be used")
        self.assertEqual(b.seen, [])

    def test_a_real_request_with_a_greeting_still_goes_through(self):
        app = self.make_app()
        app.cfg.set("brain.smalltalk", True)
        b = self.script(app, [{"final": "Opened."}])
        res = app.ask("hello, what's the capital of France", source="voice", approver=AlwaysYes())
        self.assertEqual(res.answer, "Opened.")
        self.assertEqual(len(b.seen), 1)

    def test_a_correction_or_pending_question_is_not_swallowed(self):
        app = self.make_app()
        app.cfg.set("brain.smalltalk", True)
        self.script(app, [{"final": "fine"}])
        res = app.ask("thanks", source="voice")
        self.assertTrue(res.answer)
        self.assertEqual(res.backend, "fast")
        app.dialog.observe("play jazz", "Playing jazz.", [{"tool": "music.play", "args": {"query": "jazz"}, "ok": True}], True, "voice")
        r = app.dialog.resolve("no thanks")
        self.assertNotEqual(r.rule, "correction")

    def test_it_is_recorded_for_diagnostics(self):
        app = self.make_app()
        app.cfg.set("brain.smalltalk", True)
        app.ask("hello", source="voice")
        self.assertIn("chat", app.diag.explain().lower() + " " + app.diag.items[-1]["path"])
        self.assertEqual(app.diag.items[-1]["path"], "chat")

    def test_good_morning_still_gives_the_briefing(self):
        from pacman_ai.core import offline
        self.assertEqual(offline.intent("good morning")["tool"], "briefing.run")
        app = self.make_app()
        app.cfg.set("brain.smalltalk", True)
        app.cfg.set("brain.fast_path", True)
        res = app.ask("good morning", source="voice", approver=AlwaysYes())
        self.assertEqual(res.steps[0]["tool"], "briefing.run")
        self.assertEqual(res.backend, "fast")


class LeanPrompt(PMCase):
    def test_plain_questions_get_a_much_smaller_prompt(self):
        app = self.make_app()
        full, _ = app.context.build("what is the capital of France", [])
        lean, msgs = app.context.build("what is the capital of France", [], lean=True)
        self.assertLess(len(lean), len(full) * 0.8)
        self.assertEqual(msgs[-1]["content"], "what is the capital of France")
        self.assertIn("tools.find", lean)
        self.assertLessEqual(lean.count("\n- ") + lean.count("\n  "), 400)

    def test_memories_that_match_survive_in_the_lean_prompt(self):
        app = self.make_app()
        app.memory.add("The user's dog is called Biscuit", "fact", "", 3)
        lean, _ = app.context.build("what is my dog called", [], lean=True)
        self.assertIn("Biscuit", lean)

    def test_the_orchestrator_uses_it_for_plain_questions_but_not_for_actions(self):
        app = self.make_app()
        app.cfg.set("brain.lean_prompt", True)
        b = self.script(app, [{"final": "Paris."}, {"final": "ok"}])
        app.ask("what is the capital of France", source="voice", approver=AlwaysYes())
        lean_len = len(b.systems[0])
        app.cfg.set("brain.lean_prompt", False)
        self.script(app, [{"final": "Paris."}])
        b2 = app.router.backends["ollama"]
        app.ask("what is the capital of France", source="voice", approver=AlwaysYes())
        self.assertLess(lean_len, len(b2.systems[0]))
        app.cfg.set("brain.lean_prompt", True)
        b3 = self.script(app, [{"final": "done"}])
        app.ask("open my downloads folder and then list the biggest files, and also delete the temp ones", source="voice", approver=AlwaysYes())
        self.assertGreater(len(b3.systems[0]), lean_len)

    def test_hard_and_tool_requests_keep_their_tools(self):
        app = self.make_app()
        app.cfg.set("brain.lean_prompt", True)
        b = self.script(app, [{"final": "ok"}])
        app.ask("open firefox and search for the latest linux kernel release notes then summarise them", source="voice", approver=AlwaysYes())
        self.assertIn("AVAILABLE TOOLS", b.systems[0])
        self.assertGreater(len(b.systems[0]), 3000)


class FastModel(unittest.TestCase):
    def backend(self, models, **cfg):
        c = Cfg({"brain.ollama_model": "llama3.1:8b", "brain.ollama_url": "http://127.0.0.1:11434", **cfg})
        b = OllamaBackend(c)
        b._models = lambda: models
        return b

    def test_picks_a_small_installed_model_for_plain_chat(self):
        b = self.backend(["llama3.1:8b", "llama3.2:3b", "nomic-embed-text", "llava:7b"])
        self.assertEqual(b._fast_model(b._models(), "llama3.1:8b"), "llama3.2:3b")
        b.want = {"lean": True}
        self.assertEqual(b._pick("llama3.1:8b"), "llama3.2:3b")
        b.want = {"lean": False}
        self.assertEqual(b._pick("llama3.1:8b"), "llama3.1:8b")        # real work stays on the big model
        b.want = {"lean": True}
        self.assertEqual(b._pick("llama3.1:8b", need_vision=True), "llava:7b")

    def test_no_small_model_or_main_is_already_small_or_switched_off(self):
        self.assertIsNone(self.backend(["llama3.1:8b"])._fast_model(["llama3.1:8b"], "llama3.1:8b"))
        small = self.backend(["llama3.2:3b", "qwen2.5:1.5b"], **{"brain.ollama_model": "llama3.2:3b"})
        self.assertIsNone(small._fast_model(small._models(), "llama3.2:3b"))
        off = self.backend(["llama3.1:8b", "llama3.2:3b"], **{"brain.auto_fast": False})
        self.assertIsNone(off._fast_model(off._models(), "llama3.1:8b"))

    def test_an_explicit_fast_model_wins(self):
        b = self.backend(["llama3.1:8b", "llama3.2:3b", "qwen2.5:1.5b"], **{"brain.fast_model": "qwen2.5:1.5b"})
        self.assertEqual(b._fast_model(b._models(), "llama3.1:8b"), "qwen2.5:1.5b")
        missing = self.backend(["llama3.1:8b"], **{"brain.fast_model": "nope:1b"})
        self.assertIsNone(missing._fast_model(missing._models(), "llama3.1:8b"))

    def test_your_own_trained_model_is_never_overridden(self):
        b = self.backend(["pacman:latest", "llama3.2:3b"], **{"brain.ollama_model": "pacman"})
        b.want = {"lean": True}
        self.assertEqual(b._pick("pacman"), "pacman:latest")

    def test_small_model_gets_a_small_window(self):
        sent = {}
        import pacman_ai.core.brain as brain
        b = self.backend(["llama3.1:8b", "llama3.2:3b"])
        b.want = {"lean": True}
        orig = brain._post
        brain._post = lambda url, payload, headers, timeout: (sent.update(payload), {"message": {"content": "{\"final\": \"hi\"}"}})[1]
        try:
            b.complete([{"role": "user", "content": "hi"}], "sys")
        finally:
            brain._post = orig
        self.assertEqual(sent["model"], "llama3.2:3b")
        self.assertEqual(sent["options"]["num_ctx"], 4096)

    def test_self_audit_suggests_one(self):
        app = PMCaseHelper.app()
        ob = app.router.backends["ollama"]
        ob._models = lambda: ["llama3.1:8b"]
        ob.available = lambda: True
        app.cfg.set("brain.lean_prompt", True)
        app.cfg.set("brain.ollama_model", "llama3.1:8b")
        from pacman_ai.dev import selfaudit
        text = selfaudit.text(app)
        self.assertIn("small fast model", text)


class PMCaseHelper(PMCase):
    @classmethod
    def app(cls):
        c = cls("runTest")
        c.setUp()
        return c.make_app()

    def runTest(self):
        pass


if __name__ == "__main__":
    unittest.main()
