"""Where each memory came from, and forgetting by source (blueprint 276). Real memory store and registry."""
from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import Approver


class No(Approver):
    def __init__(self):
        self.asked = []

    def request(self, req):
        self.asked.append(req)
        return False


class Sources(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.m = self.app.memory

    def test_sources_recorded_and_listed(self):
        self.m.add("Falcon ships in March", source="document: falcon-plan.pdf")
        self.m.add("Falcon budget is 40k", source="document: falcon-plan.pdf")
        self.m.add("I like tea", source="you said it")
        self.app.db.run("INSERT INTO memories(ts,kind,text,tags,importance) VALUES (1,'fact','an old memory','',1)")   # pre-migration row
        rows = {r["source"]: r["n"] for r in self.m.sources()}
        self.assertEqual(rows, {"document: falcon-plan.pdf": 2, "you said it": 1, "not recorded (older memory)": 1})
        new = self.m.correct(self.m.from_source("you said it")[0]["id"], "I like green tea")
        self.assertEqual(self.app.db.one("SELECT source FROM memories WHERE id=?", (new,))["source"], "your correction (was: you said it)")

    def test_like_patterns_are_literal(self):
        self.m.add("a", source="report_v2 50%.pdf")
        self.m.add("b", source="reportXv2 50Y.pdf")
        self.assertEqual([r["text"] for r in self.m.from_source("report_v2 50%")], ["a"])        # _ and % aren't wildcards
        self.assertEqual(self.m.from_source(""), [])

    def test_forget_by_source_asks_and_keeps_others(self):
        self.m.add("Falcon ships in March", source="document: falcon-plan.pdf")
        self.m.add("I like tea", source="you said it")
        no = No()
        r = self.app.registry.call("memory.forget_source", {"source": "falcon-plan.pdf"}, CallContext(approver=no))
        self.assertFalse(r.ok)
        self.assertEqual(len(no.asked), 1)
        self.assertEqual(len(self.m.from_source("falcon")), 1)                                   # a 'no' changed nothing
        r = self.app.registry.call("memory.forget_source", {"source": "falcon-plan.pdf"}, CallContext(approver=AlwaysYes()))
        self.assertIn("Forgot 1 memory that came from 'falcon-plan.pdf'. The source itself was not touched.", r.output)
        self.assertEqual(self.m.from_source("falcon"), [])
        self.assertEqual(len(self.m.from_source("you said it")), 1)
        r = self.app.registry.call("memory.forget_source", {"source": "nothing like this"}, CallContext(approver=AlwaysYes()))
        self.assertIn("No memories came from", r.output)

    def test_the_tools_record_their_source(self):
        self.app.registry.call("memory.add", {"text": "my locker is number 12"}, CallContext(approver=AlwaysYes(), source="chat"))
        rows = self.m.from_source("you said it")
        self.assertTrue(any("locker" in r["text"] for r in rows), self.m.sources())
        out = self.app.registry.call("memory.sources", {}, CallContext(approver=AlwaysYes())).output
        self.assertIn("you said it", out)

    def test_routing(self):
        self.assertEqual(offline.intent("where do your memories come from")["tool"], "memory.sources")
        r = offline.intent("forget everything you learned from falcon-plan.pdf")
        self.assertEqual((r["tool"], r["args"]), ("memory.forget_source", {"source": "falcon-plan.pdf"}))
