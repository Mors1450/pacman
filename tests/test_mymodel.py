import json
import unittest

from base import AlwaysYes, PMCase
from pacman_ai.core import mymodel
from pacman_ai.ext.registry import Tool


class MyModel(PMCase):
    def test_modelfile_text(self):
        t = mymodel.modelfile("qwen2.5:7b", 8192, "/x/lora.gguf")
        self.assertTrue(t.startswith("FROM qwen2.5:7b\nADAPTER /x/lora.gguf\n"))
        self.assertIn("PARAMETER num_ctx 8192", t)
        self.assertIn("You are Pakman", t)
        self.assertNotIn("ADAPTER", mymodel.modelfile("llama3.1:8b"))

    def test_traces_record_clean_runs_only_and_export(self):
        app = self.make_app()
        app.registry.register(Tool("demo.one", "step", {}, lambda: "one", risk=0))
        app.registry.register(Tool("demo.bad", "fails", {}, lambda: 1 / 0, risk=0))
        app.registry.register(Tool("web.fake", "web", {}, lambda: "page", risk=1, untrusted=True))
        self.script(app, [{"tool": "demo.one", "args": {}}, {"final": "all done"}])
        app.ask("please run the first demo step", approver=AlwaysYes())                       # clean -> recorded
        self.script(app, [{"tool": "demo.bad", "args": {}}, {"final": "it failed"}])
        app.ask("please run the failing demo step", approver=AlwaysYes())                     # a tool failed -> not recorded
        self.script(app, [{"tool": "web.fake", "args": {}}, {"final": "read it"}])
        app.ask("read the web page for me please", approver=AlwaysYes())                      # untrusted content -> not recorded
        self.script(app, [{"final": "Hello there"}])
        app.ask("say hello to me", approver=AlwaysYes())                                      # plain chat -> recorded (0 tool steps)
        self.assertEqual(app.traces.count(), 2)
        self.assertEqual(app.traces.with_tools(), 1)
        out = f"{self.home}/train.jsonl"
        info = app.traces.export(out)
        self.assertEqual(info["examples"], 2)
        rows = [json.loads(l) for l in open(out, encoding="utf-8")]
        first = next(r for r in rows if "first demo" in r["messages"][1]["content"])
        roles = [m["role"] for m in first["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "user", "assistant"])          # system, ask, tool call, result, final
        self.assertEqual(json.loads(first["messages"][2]["content"])["tool"], "demo.one")
        self.assertEqual(json.loads(first["messages"][-1]["content"])["final"], "all done")
        self.assertEqual(app.traces.export(out, min_steps=1)["examples"], 1)

    def test_bad_rating_excludes_the_trace_and_secrets_are_redacted(self):
        app = self.make_app()
        self.script(app, [{"final": "key is sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV ok"}])
        app.ask("tell me something useful please", approver=AlwaysYes())
        self.assertEqual(app.traces.count(), 1)
        self.assertNotIn("ABCDEFGH", app.db.one("SELECT convo FROM traces")["convo"])
        app.learning.feedback(-1, "wrong")
        self.assertEqual(app.traces.count(), 0)
        self.assertEqual(app.traces.export(f"{self.home}/t.jsonl")["examples"], 0)

    def test_can_be_switched_off_and_cleared(self):
        app = self.make_app()
        app.cfg.set("learning.record_traces", False)
        self.script(app, [{"final": "ok then"}])
        app.ask("say something to me now", approver=AlwaysYes())
        self.assertEqual(app.traces.count(), 0)
        app.cfg.set("learning.record_traces", True)
        self.script(app, [{"final": "ok then"}])
        app.ask("say something else to me", approver=AlwaysYes())
        self.assertEqual(app.traces.clear(), 1)

    def test_status_text(self):
        app = self.make_app()
        self.assertIn("Training examples recorded", mymodel.status(app.cfg, app.traces))


if __name__ == "__main__":
    unittest.main()
