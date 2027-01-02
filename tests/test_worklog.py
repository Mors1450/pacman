"""Blueprint 13: when a chat turn ran several actions and one didn't work, the reply ends with Pakman's own account
(done and checked / done but not checked / didn't work), whatever the model's prose claims. Scripted model (MOCK)."""
import unittest

from base import PMCase

from pacman_ai.core.worklog import ledger, spoken
from pacman_ai.ext.registry import Tool


class Ledger(unittest.TestCase):
    def test_quiet_when_nothing_failed_or_only_one_action(self):
        ok = {"tool": "a.do", "ok": True, "verified": True, "args": {}}
        self.assertEqual(ledger([ok, {**ok, "tool": "b.do"}]), "")
        self.assertEqual(ledger([{"tool": "a.do", "ok": False, "summary": "no", "args": {}}]), "")
        self.assertEqual(ledger([]), "")

    def test_three_groups(self):
        line = ledger([{"tool": "app.open", "ok": True, "verified": True, "args": {"name": "notepad"}},
                       {"tool": "app.type", "ok": True, "verified": None, "args": {"text": "secret words"}},
                       {"tool": "fs.move", "ok": False, "summary": "the target folder doesn't exist\nmore", "args": {"src": "a"}}])
        self.assertTrue(line.startswith("What actually happened - "))
        self.assertIn("done and checked: app.open", line)
        self.assertIn("done, not independently checked: app.type", line)
        self.assertIn("didn't work: fs.move (the target folder doesn't exist)", line)
        self.assertNotIn("secret words", line)                       # never argument values

    def test_a_retry_that_worked_counts_as_working(self):
        steps = [{"tool": "a.do", "ok": False, "summary": "busy", "args": {"x": 1}},
                 {"tool": "a.do", "ok": True, "verified": True, "args": {"x": 1}},
                 {"tool": "b.do", "ok": True, "verified": True, "args": {}}]
        self.assertEqual(ledger(steps), "")

    def test_read_only_lookups_are_left_out(self):
        class Reg:
            def get(self, name):
                return type("T", (), {"risk": 0 if name == "web.search" else (lambda a: (3, "x"))})()
        steps = [{"tool": "web.search", "ok": False, "summary": "offline", "args": {}},
                 {"tool": "mail.send", "ok": False, "summary": "denied", "args": {}}]
        self.assertEqual(ledger(steps, Reg()), "")                   # one action left: no ledger
        steps.append({"tool": "mail.draft", "ok": True, "verified": None, "args": {}})
        line = ledger(steps, Reg())
        self.assertIn("didn't work: mail.send (denied)", line)
        self.assertNotIn("web.search", line)

    def test_spoken_form(self):
        txt = "I moved them.\n\nWhat actually happened - done and checked: app.open | didn't work: fs.move (x)."
        self.assertEqual(spoken(txt), "I moved them.\n\nSome of that didn't work; the details are on screen.")
        self.assertEqual(spoken("plain answer"), "plain answer")


class InChat(PMCase):
    def test_model_claiming_success_still_gets_the_real_account(self):
        app = self.make_app()
        app.registry.register(Tool("t.good", "mock: works", {}, lambda: "did the good thing", 1, "test"))

        def broken():
            raise RuntimeError("the disk is full")
        app.registry.register(Tool("t.bad", "mock: fails", {}, broken, 1, "test"))
        self.script(app, [{"tool": "t.good", "args": {}}, {"tool": "t.bad", "args": {}},
                          *[{"final": "All done, everything worked perfectly!"}] * 4])
        res = app.ask("do the two things", source="user")
        self.assertIn("All done", res.answer)                        # the model's words are kept...
        self.assertIn("What actually happened -", res.answer)        # ...followed by the tools' own account
        self.assertIn("didn't work: t.bad", res.answer)
        self.assertIn("t.good", res.answer.split("What actually happened")[1])

    def test_no_line_when_everything_worked(self):
        app = self.make_app()
        app.registry.register(Tool("t.one", "mock", {}, lambda: "one done", 1, "test"))
        app.registry.register(Tool("t.two", "mock", {}, lambda: "two done", 1, "test"))
        self.script(app, [{"tool": "t.one", "args": {}}, {"tool": "t.two", "args": {}}, {"final": "Both done."}])
        res = app.ask("do both", source="user")
        self.assertNotIn("What actually happened", res.answer)
