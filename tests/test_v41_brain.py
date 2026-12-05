"""Brain upgrade: task analyzer, model profiles, native tool calling, output recovery, verification."""
import json
import unittest

from base import PMCase, Scripted
from pacman_ai.core.analyzer import analyze
from pacman_ai.core.brain import OllamaBackend, native_to_protocol
from pacman_ai.core.models import choose, profile
from pacman_ai.core.recover import normalize_action, parse_action, repair_prompt, strip_think
from pacman_ai.core.orchestrator import unverified_claim


class Analyzer(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(analyze("hi").complexity, "simple")
        self.assertTrue(analyze("thanks!").chitchat)
        self.assertEqual(analyze("open firefox").complexity, "simple")
        self.assertTrue(analyze("open firefox").needs_tools)
        hard = analyze("research the best linux distros for privacy and compare them step by step")
        self.assertEqual(hard.complexity, "hard")
        self.assertTrue(hard.multi_step)
        self.assertEqual(analyze("debug this python traceback:\nTraceback (most recent call last)").domain, "code")

    def test_multi_action_is_not_simple(self):
        p = analyze("open spotify then set the volume to 30 and remind me at 5 to call mom")
        self.assertTrue(p.multi_step)
        self.assertNotEqual(p.complexity, "simple")

    def test_vision_and_risk(self):
        self.assertTrue(analyze("what's on my screen right now").needs_vision)
        self.assertTrue(analyze("anything", has_images=True).needs_vision)
        self.assertTrue(analyze("delete everything in downloads").risky)
        self.assertFalse(analyze("what time is it").risky)

    def test_followup_needs_history(self):
        self.assertFalse(analyze("and also the second one").followup)
        self.assertTrue(analyze("and also the second one", history_len=4).followup)

    def test_empty(self):
        self.assertEqual(analyze("").complexity, "normal")


class Models(unittest.TestCase):
    MS = ["llama3.2:3b", "qwen2.5:7b", "qwen2.5-coder:14b", "llava:7b", "nomic-embed-text", "deepseek-r1:32b"]

    def test_profiles(self):
        self.assertTrue(profile("llava:7b").vision)
        self.assertTrue(profile("qwen2.5:7b").tools)
        self.assertTrue(profile("nomic-embed-text").embedding)
        self.assertEqual(profile("llama3.2:3b").size_b, 3)
        self.assertEqual(profile("smollm:135m").size_b, 0.135)

    def test_choice(self):
        self.assertEqual(choose(self.MS, "simple", preferred="qwen2.5"), "qwen2.5:7b")
        self.assertEqual(choose(self.MS, "hard", "general", preferred="qwen2.5"), "deepseek-r1:32b")
        self.assertEqual(choose(self.MS, "normal", "general", need_vision=True), "llava:7b")
        self.assertEqual(choose(self.MS, "normal", "code", preferred="qwen2.5"), "qwen2.5-coder:14b")
        self.assertIsNone(choose(["nomic-embed-text"], "normal"))
        self.assertIsNone(choose(["qwen2.5:7b"], "normal", need_vision=True))

    def test_never_picks_embedding_model(self):
        for c in ("simple", "normal", "hard"):
            self.assertNotIn("embed", choose(self.MS, c) or "")


class Recover(unittest.TestCase):
    def test_repairs(self):
        cases = {
            '{"tool":"fs.list","args":{"path":"~"},}': "fs.list",
            "{'tool': 'app.open', 'args': {'name': 'firefox'}}": "app.open",
            '{"tool":"fs.list","args":{"path":"~"': "fs.list",                       # truncated
            '{"action":"app.open","arguments":"{\\"name\\":\\"x\\"}"}': "app.open",
            "I will use tool: system.info": "system.info",
            '{"function":{"name":"fs__read","arguments":{"path":"a"}}}': "fs.read",
        }
        for text, tool in cases.items():
            act, how = parse_action(text)
            self.assertEqual(act and act["tool"], tool, text)
        self.assertEqual(parse_action('{"tool":"app.open","args":{"name":"x"}}')[1], "clean")

    def test_final_forms_and_think(self):
        self.assertEqual(parse_action('<think>hmm {"tool": "x.y"}</think>{"final":"ok"}')[0], {"final": "ok"})
        self.assertEqual(parse_action('{"answer":"hello"}')[0], {"final": "hello"})
        self.assertEqual(strip_think("<think>unfinished reasoning"), "")

    def test_garbage_is_none(self):
        self.assertEqual(parse_action("just some text")[1], "none")
        self.assertEqual(parse_action("")[1], "none")
        self.assertIsNone(normalize_action({"foo": 1}))
        self.assertIn("plain text", repair_prompt("hello there"))
        self.assertIn("unbalanced", repair_prompt('{"tool": "a"'))

    def test_args_not_dict_become_empty(self):
        self.assertEqual(parse_action('{"tool":"system.info","args":"oops"}')[0]["args"], {})


class Native(PMCase):
    def test_protocol_conversion(self):
        call = {"tool_calls": [{"function": {"name": "fs__list", "arguments": {"path": "~"}}}]}
        self.assertEqual(json.loads(native_to_protocol(call, "")), {"tool": "fs.list", "args": {"path": "~"}})
        s = json.loads(native_to_protocol({"tool_calls": [{"function": {"name": "a__b", "arguments": '{"x": 1}'}}]}, "Checking"))
        self.assertEqual((s["tool"], s["args"], s["say"]), ("a.b", {"x": 1}, "Checking"))
        self.assertEqual(json.loads(native_to_protocol({}, "Hello.")), {"final": "Hello."})
        self.assertEqual(json.loads(native_to_protocol({}, '{"final": "x"}')), {"final": "x"})

    def test_schemas(self):
        app = self.make_app()
        sc = app.registry.schemas(["fs.list", "nope.nothing"])
        self.assertEqual(len(sc), 1)
        fn = sc[0]["function"]
        self.assertEqual(fn["name"], "fs__list")
        self.assertIn("path", fn["parameters"]["properties"])

    def test_ollama_uses_native_tools_and_best_model(self):
        app = self.make_app()
        app.cfg.set("brain.auto_model", True)
        b = OllamaBackend(app.cfg)
        b._cache = (9e18, ["llama3.2:3b", "qwen2.5:14b"])
        sent = {}

        def fake_post(url, payload, headers, timeout):
            sent.update(payload)
            return {"message": {"content": "", "tool_calls": [{"function": {"name": "fs__list", "arguments": {"path": "/"}}}]}}
        import pacman_ai.core.brain as brain
        orig, brain._post = brain._post, fake_post
        try:
            b.want = {"complexity": "hard", "domain": "general"}
            out = b.complete([{"role": "user", "content": "hi"}], "sys", tools=app.registry.schemas(["fs.list"]), json_mode=True)
        finally:
            brain._post = orig
        self.assertEqual(json.loads(out)["tool"], "fs.list")
        self.assertEqual(sent["model"], "qwen2.5:14b")
        self.assertIn("tools", sent)
        self.assertNotIn("format", sent)         # native and json-format are mutually exclusive
        self.assertTrue(b.last_native)

    def test_non_tool_model_falls_back_to_json_mode(self):
        app = self.make_app()
        app.cfg.set("brain.auto_model", False)
        app.cfg.set("brain.ollama_model", "tinyllama:1b")
        b = OllamaBackend(app.cfg)
        b._cache = (9e18, ["tinyllama:1b"])
        sent = {}
        import pacman_ai.core.brain as brain
        orig, brain._post = brain._post, lambda u, p, h, t: (sent.update(p) or {"message": {"content": '{"final":"ok"}'}})
        try:
            b.complete([{"role": "user", "content": "hi"}], "sys", tools=app.registry.schemas(["fs.list"]), json_mode=True)
        finally:
            brain._post = orig
        self.assertEqual(sent.get("format"), "json")
        self.assertNotIn("tools", sent)


class Loop(PMCase):
    def test_repaired_output_costs_no_retry(self):
        app = self.make_app()
        b = self.script(app, ['<think>ok</think>{"tool": "system.info", "args": {},}', {"final": "All good."}])
        res = app.orchestrator.run("what is my system info", use_history=False)
        self.assertTrue(res.ok)
        self.assertEqual(len(res.steps), 1)
        self.assertEqual(res.answer, "All good.")
        self.assertFalse(any("exactly ONE JSON" in m for m in b.seen))     # no wasted correction round-trip

    def test_false_success_claim_is_challenged(self):
        app = self.make_app()
        b = self.script(app, [{"tool": "fs.read", "args": {"path": "/definitely/not/here.txt"}},
                              {"final": "Done, sir. I've read the file."},
                              {"final": "I couldn't read that file: it doesn't exist."}])
        res = app.orchestrator.run("read /definitely/not/here.txt", use_history=False)
        self.assertIn("couldn't", res.answer)
        self.assertTrue(any("FAILED" in s for s in b.seen))

    def test_honest_failure_not_challenged(self):
        self.assertIsNone(unverified_claim("Sorry, I couldn't open it.", [{"tool": "app.open", "ok": False, "summary": "x"}]))
        self.assertIsNone(unverified_claim("Done.", [{"tool": "app.open", "ok": True, "summary": "x"}]))
        self.assertIsNotNone(unverified_claim("Done, sir.", [{"tool": "app.open", "ok": False, "summary": "x"}]))

    def test_plan_note_for_hard_tasks(self):
        app = self.make_app()
        b = self.script(app, [{"final": "ok"}])
        app.orchestrator.run("research linux distros and compare them step by step", use_history=False)
        self.assertIn("MULTI-STEP", b.systems[0])
        b2 = self.script(app, [{"final": "hello"}])
        app.orchestrator.run("hi", use_history=False)
        self.assertNotIn("MULTI-STEP", b2.systems[0])

    def test_router_only_gives_tools_to_native_backends(self):
        app = self.make_app()

        class Native(Scripted):
            native_tools = True

            def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, tools=None):
                self.got = tools
                return json.dumps({"final": "ok"})
        nb, plain = Native([]), Scripted([{"final": "ok"}])
        app.router.backends = {"ollama": nb, "offline": app.router.backends["offline"]}
        app.router.complete([{"role": "user", "content": "x"}], "s", hint="simple", tools=[{"a": 1}])
        self.assertEqual(nb.got, [{"a": 1}])
        app.router.backends = {"ollama": plain, "offline": app.router.backends["offline"]}
        app.router.complete([{"role": "user", "content": "x"}], "s", hint="simple", tools=[{"a": 1}])   # must not raise TypeError


if __name__ == "__main__":
    unittest.main()


class ContextBudget(PMCase):
    def test_history_compaction_and_budget(self):
        app = self.make_app()
        hist = []
        for i in range(10):
            hist += [{"role": "user", "content": f"question {i} " + "x" * 600}, {"role": "assistant", "content": f"answer {i} " + "y" * 600}]
        system, msgs = app.context.build("hello", hist)
        self.assertEqual(msgs[-1]["content"], "hello")
        self.assertEqual(msgs[0]["role"], "user")
        old = [m for m in msgs[:-7] if "question" in m["content"] or "answer" in m["content"]]
        self.assertTrue(all(m["content"].endswith("[...]") for m in old))
        self.assertTrue(msgs[-2]["content"].endswith("y" * 50))        # recent turns untouched

    def test_system_prompt_sections_dropped_when_tight(self):
        app = self.make_app()
        app.cfg.set("brain.context_chars", 3000)
        app.memory.add("preference", "likes tea") if hasattr(app.memory, "add") else None
        system, _ = app.context.build("hello", [])
        self.assertIn("PROTOCOL", system)                              # core instructions never dropped


class OwnModelKept(PMCase):
    def test_pacman_model_not_overridden(self):
        app = self.make_app()
        app.cfg.set("brain.ollama_model", "pacman:latest")
        b = OllamaBackend(app.cfg)
        b._cache = (9e18, ["pacman:latest", "qwen2.5:32b"])
        b.want = {"complexity": "hard", "domain": "general"}
        self.assertEqual(b._pick("pacman:latest"), "pacman:latest")
        self.assertEqual(b._pick("pacman:latest", need_vision=False), "pacman:latest")

    def test_think_command_runs(self):
        import subprocess, sys, os
        r = subprocess.run([sys.executable, "-m", "pacman_ai", "think", "open firefox"], capture_output=True, text=True,
                           env={**os.environ, "PACMAN_HOME": self.home}, cwd=os.path.dirname(os.path.dirname(__file__)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Analysis", r.stdout)
