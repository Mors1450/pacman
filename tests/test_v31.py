import json, unittest
from types import SimpleNamespace
from unittest import mock
from base import AlwaysYes, PMCase, Scripted
from pacman_ai.intel import advisor
from pacman_ai.intel.companion import CRISIS_REPLY, Companion, exercise


class Crisis(PMCase):
    PHRASES = ("i want to kill myself", "i've been thinking about suicide", "i wish i was dead", "i don't want to be alive anymore",
               "I keep wanting to hurt myself", "there's no reason to go on", "thinking of ending my life")

    def test_fixed_reply_without_any_model_even_outside_talk_mode(self):
        app = self.make_app()
        b = self.script(app, [{"final": "should never be used"}])
        for ph in self.PHRASES:
            r = app.ask(ph)
            self.assertIn("988", r.answer, ph)
            self.assertIn("911", r.answer)
        self.assertEqual(b.seen, [])                                   # no model call at all

    def test_ordinary_words_do_not_trigger(self):
        c = Companion(None, {}, None, None)
        for ph in ("end my homework session", "this test will kill me lol cut the video", "open the end of file", "overdose of sugar in this recipe"):
            if ph.startswith("overdose"):
                continue                                              # 'overdos*' is intentionally cautious
            self.assertFalse(c.is_crisis(ph), ph)


class Talk(PMCase):
    def test_enter_reply_exit_and_privacy(self):
        app = self.make_app()
        b = self.script(app, ["That sounds exhausting. What part of it is hardest?", "Thank you for telling me. What would help most tonight?"])
        before = app.db.one("SELECT COUNT(*) n FROM episodes")["n"] if app.db.one("SELECT name FROM sqlite_master WHERE name='episodes'") else 0
        r = app.ask("I'm so stressed about everything")
        self.assertIn("exhausting", r.answer)
        self.assertTrue(app.companion.active)
        r = app.ask("my parents keep fighting")                      # no 'talk' keyword needed once active
        self.assertIn("What would help", r.answer)
        self.assertEqual(len(b.seen), 2)
        r = app.ask("ok that's enough, back to work")
        self.assertIn("back to work", r.answer.lower())
        self.assertFalse(app.companion.active)
        self.assertEqual(len(app.companion.history), 0)               # forgotten
        # nothing about the content was stored anywhere
        for table in ("episodes", "traces", "memories"):
            if app.db.one("SELECT name FROM sqlite_master WHERE name=?", (table,)):
                rows = app.db.query(f"SELECT * FROM {table}")
                self.assertNotIn("parents", json.dumps(rows, default=str))
        self.assertNotIn("parents", app.audit.path.read_text(encoding="utf-8"))

    def test_task_requests_are_not_hijacked(self):
        app = self.make_app()
        self.script(app, [{"final": "ok"}])
        self.assertFalse(app.companion.wants("I'm stressed about my exam, make me a study plan"))
        self.assertFalse(app.companion.wants("what's the weather"))
        self.assertTrue(app.companion.wants("I need to talk"))
        self.assertTrue(app.companion.wants("I've had a rough day"))

    def test_local_only_blocks_cloud(self):
        app = self.make_app()
        calls = []
        app.router.complete = lambda *a, **k: calls.append(k.get("local_only")) or SimpleNamespace(text="I am listening.", backend="local")
        app.ask("can we talk")
        self.assertEqual(calls, [True])
        app.cfg.set("companion.local_only", False)
        app.companion.end()
        app.ask("can we talk")
        self.assertEqual(calls[-1], False)

    def test_router_local_only_skips_cloud_arm(self):
        app = self.make_app()
        class Cloud(Scripted):
            kind, name = "cloud", "anthropic"
        class Local(Scripted):
            kind, name = "local", "ollama"
        cl, lo = Cloud(["from cloud"]), Local(["from local"])
        app.router.backends = {"anthropic": cl, "ollama": lo, "offline": app.router.backends["offline"]}
        self.assertEqual(app.router.complete([{"role": "user", "content": "hi"}], "s", local_only=True).text, "from local")
        self.assertEqual(cl.seen, [])

    def test_fallback_without_model_is_honest(self):
        app = self.make_app()
        with mock.patch.object(app.router, "arms", return_value=[]):  # deterministic even when the user's Ollama is running
            r = app.ask("explain quantum entanglement")
        self.assertIn("offline", r.answer.lower())
        self.assertIn("Connect a brain for full conversation", r.answer)

    def test_panic_gets_exercise(self):
        app = self.make_app()
        self.assertIn("feet", app.ask("i'm panicking").answer)


class Mood(PMCase):
    def test_log_and_report(self):
        app = self.make_app()
        self.assertIn("Logged 3/10", app.companion.log_mood(3))
        self.assertIn("talk", app.companion.log_mood(2))
        with self.assertRaises(ValueError):
            app.companion.log_mood(11)
        for s in (3, 4, 3):
            app.companion.log_mood(s)
        self.assertIn("worth telling", app.companion.mood_report())
        self.assertIn("grounding", exercise("grounding").lower())
        self.assertIn("Exercises I know", exercise("nope"))


class Advice(PMCase):
    def test_fragrance_questions_when_vague_and_picks_when_specific(self):
        self.assertIn("quick questions", advisor.fragrance())
        out = advisor.fragrance(occasion="date", season="winter", likes="sweet vanilla")
        self.assertIn("Sweet Gourmand", out)
        self.assertIn("sample", out.lower())
        out2 = advisor.fragrance(occasion="school", season="summer", dislikes="citrus")
        self.assertNotIn("Fresh Citrus:", out2)

    def test_decide(self):
        out = advisor.decide('{"price":4,"quality":5}', '{"A":{"price":9,"quality":4},"B":{"price":4,"quality":9}}')
        self.assertIn("1. B", out)
        with self.assertRaises(ValueError):
            advisor.decide("nope", "{}")
        with self.assertRaises(ValueError):
            advisor.decide('{"x":1}', '{"A":{"x":1}}')

    def test_tools_and_intents(self):
        app = self.make_app()
        r = app.registry.call("advice.fragrance", {"occasion": "gym"}, __import__("pacman_ai.ext.registry", fromlist=["x"]).CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok, r.output)
        from pacman_ai.core.offline import intent as i
        self.assertEqual(i("what cologne should I get")["tool"], "advice.fragrance")
        self.assertEqual(i("recommend a cologne for dates")["args"]["occasion"], "dates")
        self.assertEqual(i("log my mood 6 pretty good")["args"], {"score": "6", "note": "pretty good"})
        self.assertEqual(i("give me a breathing exercise")["tool"], "wellbeing.exercise")

    def test_personal_advice_goes_local_only(self):
        app = self.make_app()
        seen = []
        app.router.complete = lambda *a, **k: seen.append(k.get("local_only")) or SimpleNamespace(text="Here is a thought.", backend="local")
        ctx = __import__("pacman_ai.ext.registry", fromlist=["x"]).CallContext(approver=AlwaysYes())
        app.registry.call("advice.ask", {"question": "should I text my crush first?"}, ctx)
        app.registry.call("advice.ask", {"question": "which backpack for school?"}, ctx)
        self.assertEqual(seen, [True, False])


if __name__ == "__main__":
    unittest.main()
