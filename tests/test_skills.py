import json
import unittest

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import Tool
from pacman_ai.intel.skills import clean_args, similarity


def step(tool, ok=True, args=None, untrusted=False):
    return {"tool": tool, "ok": ok, "summary": "", "args": args or {}, "untrusted": untrusted}


class SkillLearning(PMCase):
    def test_learns_from_successful_multistep_task_and_dedupes(self):
        app = self.make_app()
        sk = app.skills
        sid = sk.learn("organize my downloads folder by file type", [step("fs.list", args={"path": "~/Downloads"}), step("terminal.run", args={"command": "mkdir pics"})], True)
        self.assertIsNotNone(sid)
        again = sk.learn("organize my downloads folder by file type please", [step("fs.list"), step("terminal.run")], True)
        self.assertEqual(again, sid)                                   # same job -> same recipe, not a duplicate
        self.assertEqual(sk.count(), 1)
        self.assertEqual(sk.list()[0]["wins"], 2)

    def test_does_not_learn_when_it_should_not(self):
        sk = self.make_app().skills
        two = [step("fs.list"), step("terminal.run")]
        self.assertIsNone(sk.learn("do the thing with the files please", two, False))                    # failed task
        self.assertIsNone(sk.learn("do the thing with the files please", [step("fs.list")], True))        # one step: trivial
        self.assertIsNone(sk.learn("do the thing with the files please", two, True, source="scheduler"))  # unattended source
        self.assertIsNone(sk.learn("do the thing with the files please", [step("system.time"), step("memory.add")], True))
        self.assertIsNone(sk.learn("do the thing with the files please", [step("browser.fetch", untrusted=True), step("terminal.run")], True))
        self.assertEqual(sk.count(), 0)

    def test_args_are_scrubbed(self):
        out = clean_args({"path": "/tmp/x", "content": "A" * 500, "token": "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWX", "n": 3})
        self.assertEqual(out["content"], "<text omitted>")
        self.assertNotIn("ABCDEFGH", json.dumps(out))
        self.assertEqual(out["n"], 3)

    def test_relevance_and_retirement(self):
        sk = self.make_app().skills
        sid = sk.learn("back up my notes folder to the usb drive", [step("fs.copy"), step("fs.list")], True)
        self.assertTrue(sk.relevant("please back up the notes folder to usb"))
        self.assertEqual(sk.relevant("what is the weather in paris"), [])
        for _ in range(6):
            sk.record_outcome([sid], False)
        self.assertEqual(sk.relevant("back up my notes folder to the usb drive"), [])          # kept failing -> retired
        self.assertGreater(similarity("copy photos now", "copy photos now"), 0.99)

    def test_end_to_end_second_request_gets_the_recipe(self):
        app = self.make_app()
        app.registry.register(Tool("demo.one", "first step", {}, lambda: "one", risk=0))
        app.registry.register(Tool("demo.two", "second step", {"x?": "arg"}, lambda x="": "two", risk=0))
        b = self.script(app, [{"tool": "demo.one", "args": {}}, {"tool": "demo.two", "args": {"x": "hello"}}, {"final": "done"}])
        app.ask("sync the quarterly report with the shared drive", approver=AlwaysYes())
        self.assertEqual(app.skills.count(), 1)
        b2 = self.script(app, [{"final": "ok"}])
        app.ask("sync quarterly report to shared drive", approver=AlwaysYes())
        self.assertIn("PROVEN RECIPES", b2.systems[0])
        self.assertIn("demo.two", b2.systems[0])
        b3 = self.script(app, [{"final": "ok"}])
        app.ask("what's the capital of france", approver=AlwaysYes())
        self.assertNotIn("PROVEN RECIPES", b3.systems[0])

    def test_poisoned_web_run_is_not_learned(self):
        app = self.make_app()
        app.registry.register(Tool("web.fake", "pretend fetch", {}, lambda: "page text", risk=1, untrusted=True))
        app.registry.register(Tool("demo.two", "second step", {}, lambda: "two", risk=0))
        app.registry.register(Tool("demo.one", "first step", {}, lambda: "one", risk=0))
        self.script(app, [{"tool": "web.fake", "args": {}}, {"tool": "demo.one", "args": {}}, {"tool": "demo.two", "args": {}}, {"final": "done"}])
        app.ask("research the thing and then do the follow up work", approver=AlwaysYes())
        self.assertEqual(app.skills.count(), 0)

    def test_tools_and_slash_command(self):
        app = self.make_app()
        sid = app.skills.learn("rename all the photos in my pictures folder", [step("fs.list"), step("fs.move")], True)
        from pacman_ai.interface import commands
        self.assertIn("rename all the photos", commands.handle(app, "/skills"))
        self.assertIn("forgotten", app.registry.call("skill.forget", {"id": str(sid)}).output)
        self.assertEqual(app.skills.count(), 0)


if __name__ == "__main__":
    unittest.main()


class VerifiedOnly(PMCase):
    """A way of working is remembered only if every step that was checked passed its check - an action that reported
    'done' but whose check failed must not become a recipe that gets repeated later."""
    def test_failed_check_is_not_learned_but_unchecked_and_passed_are(self):
        sk = self.make_app().skills
        bad = [dict(step("app.open"), verified=True), dict(step("ui.act"), verified=False)]
        self.assertIsNone(sk.learn("open notepad and press the save button", bad, True))
        good = [dict(step("app.open"), verified=True), dict(step("ui.act"), verified=None)]
        self.assertIsNotNone(sk.learn("open notepad and press the save button", good, True))
