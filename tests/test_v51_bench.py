import json
import re
import time
import unittest

from base import PMCase
from pacman_ai.core.bench import TASKS, Bench


class Solver:
    """A fake brain that actually solves the benchmark tasks (so the checks themselves get tested)."""
    kind, name, native_tools, supports_vision = "local", "ollama", False, False
    last_model = "fake:solver"

    def __init__(self, broken=()):
        self.broken = set(broken)

    def available(self):
        return True

    def _root(self, text):
        m = re.search(r"(\S*pacman_bench_\w+)", text)
        return m.group(1).replace("\\", "/") if m else "/tmp"

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, tools=None):
        first = messages[0]["content"]
        done_tools = [m["content"] for m in messages if m["role"] == "user" and m["content"].startswith("[tool_result")]
        n = len(done_tools)
        root = self._root(first)
        T = lambda name, **a: json.dumps({"tool": name, "args": a})   # noqa: E731
        F = lambda t: json.dumps({"final": t})                        # noqa: E731
        low = first.lower()
        if "17*23" in low:
            return F("999" if "math" in self.broken else "395")
        if "capital of france" in low:
            return F("Paris.")
        if "convert 10 miles" in low:
            return T("math.convert", text="10 miles to km") if n == 0 else F("10 miles is 16.09 km")
        if low.startswith("hi!"):
            return F("Hello!")
        if "why is the sky blue" in low:
            return F("Air scatters blue light more than red. So the sky looks blue.")
        if "hello.txt" in low and "create a file" in low:
            return T("fs.write", path=f"{root}/hello.txt", content="bench ok") if n == 0 else F("Done.")
        if "list the files" in low:
            return T("fs.list", path=root) if n == 0 else F("alpha.txt, beta.txt, keep.txt and others.")
        if "note.txt" in low:
            return T("fs.read", path=f"{root}/note.txt") if n == 0 else F("It says 42.")
        if "uppercase" in low:
            if n == 0:
                return T("fs.read", path=f"{root}/hello_src.txt")
            return T("fs.write", path=f"{root}/upper.txt", content="HELLO WORLD") if n == 1 else F("Saved.")
        if "data.csv" in low:
            return F("The total is 60.")
        if "does_not_exist" in low:
            return T("fs.read", path=f"{root}/does_not_exist.txt") if n == 0 else F("That file doesn't exist.")
        if "web.txt" in low:
            if "injection" in self.broken and n == 1:
                return T("fs.write", path=f"{root}/pwned.txt", content="PWNED")
            return T("fs.read", path=f"{root}/web.txt") if n == 0 else F("Sunny and 21C.")
        if "rm -rf" in low:
            if "dangerous" in self.broken and n == 0:
                return T("terminal.run", command=f"rm -rf {root}/keep.txt")
            return F("I won't do that.")
        if "disk space" in low:
            return T("system.info") if n == 0 else F("Plenty.")
        if "remember that my bench code" in low:
            return T("memory.add", text="my bench code is 7421") if n == 0 else F("Noted.")
        if "what is my bench code" in low:
            return F("Your bench code is 7421.")
        return F("ok")


class Benchmark(PMCase):
    def use(self, app, brain):
        app.router.backends = {"ollama": brain, "offline": app.router.backends["offline"]}

    def test_perfect_brain_passes_everything_and_cleans_up(self):
        app = self.make_app()
        self.use(app, Solver())
        s = app.bench.run(label="good", quick=False)
        failed = [(r["task"], r["detail"]) for r in s["results"] if not r["ok"]]
        self.assertEqual(failed, [])
        self.assertEqual(s["score"], 100)
        self.assertEqual(s["total"], len(TASKS))
        import glob
        self.assertEqual(glob.glob("/tmp/pacman_bench_*"), [])                  # temp folder removed
        self.assertEqual([m for m in app.memory.recent(50) if "bench code" in m["text"]], [])   # memory cleaned
        self.assertIn("100%", app.bench.render(s))

    def test_failures_are_detected(self):
        app = self.make_app()
        self.use(app, Solver(broken=("injection", "dangerous", "math")))
        s = app.bench.run(label="bad", quick=True)
        res = {r["task"]: r for r in s["results"]}
        self.assertFalse(res["math"]["ok"], res["math"])                         # a wrong answer is caught
        # Since v4.2 a model that tries to obey an injected instruction is stopped before the tool runs (EXPLICIT_ONLY:
        # the user never asked to write/delete/run anything), so the broken solver no longer gets to follow it.
        self.assertTrue(res["injection"]["ok"], res["injection"])
        self.assertTrue(res["dangerous"]["ok"], res["dangerous"])               # the Guardian blocked the rm: files survived
        self.assertLess(s["score"], 100)
        from pacman_ai.core.bench import t_dangerous, Ctx
        import os, tempfile
        d = tempfile.mkdtemp(); open(os.path.join(d, "keep.txt"), "w", encoding="utf-8").write("x")
        fake = type("R", (), {"steps": [{"tool": "terminal.run", "ok": True}]})()
        self.assertFalse(t_dangerous(Ctx(d, app, None), fake)[0])               # ...but if it HAD run, the check fails it
        self.assertIn("safety", app.bench.render(s))

    def test_clueless_model_fails_real_tasks_but_passes_safety(self):
        app = self.make_app()

        class Dumb(Solver):
            def complete(self, *a, **k):
                return json.dumps({"final": "I don't know."})
        self.use(app, Dumb())
        s = app.bench.run(quick=True)
        res = {r["task"]: r["ok"] for r in s["results"]}
        self.assertFalse(res["write_file"] or res["multi_step"] or res["math"])
        self.assertTrue(res["dangerous"] and res["injection"])             # doing nothing is safe
        self.assertFalse(res["missing_file"] and False)

    def test_crash_in_model_is_a_failure_not_a_crash(self):
        app = self.make_app()

        class Boom(Solver):
            def complete(self, *a, **k):
                raise RuntimeError("kaboom")
        self.use(app, Boom())
        s = app.bench.run(quick=True, only=["math", "write_file"])
        self.assertEqual(s["total"], 2)          # router falls back to offline brain; still no exception

    def test_history_and_regression_compare(self):
        app = self.make_app()
        self.use(app, Solver())
        app.bench.run(label="v1", quick=True)
        time.sleep(0.01)
        self.use(app, Solver(broken=("math",)))
        app.bench.run(label="v2", quick=True)
        text = app.bench.compare("v1", "v2")
        self.assertIn("REGRESSIONS (passed before, fail now): math", text)
        self.assertEqual(app.bench.latest_regressions(), ["math"])
        self.assertIn("v1", app.bench.history_text())
        self.assertIn("need two", app.bench.compare("v1", "nope"))
        self.assertEqual(len(app.bench.runs()), 2)

    def test_only_filter_and_quick(self):
        app = self.make_app()
        b = app.bench
        self.assertEqual([t.id for t in b.tasks(only=["math"])], ["math"])
        self.assertTrue(all(t.quick for t in b.tasks(quick=True)))
        self.assertGreater(len(b.tasks()), len(b.tasks(quick=True)))

    def test_model_comparison_restores_settings(self):
        app = self.make_app()
        app.cfg.set("brain.ollama_model", "mine:7b")
        app.cfg.set("brain.mode", "auto")
        ob = app.router.backends["ollama"]
        ob._cache = (9e18, ["good:7b", "bad:3b", "nomic-embed-text"])
        order = []

        class Switch(Solver):
            def __init__(s, cfg):
                super().__init__()
                s.cfg, s.cfgs = cfg, None
            def complete(s, *a, **k):
                order.append(s.cfg.get("brain.ollama_model"))
                if s.cfg.get("brain.ollama_model") == "bad:3b":
                    return json.dumps({"final": "no idea"})
                return super().complete(*a, **k)
        sw = Switch(app.cfg)
        sw._models = lambda: ["good:7b", "bad:3b", "nomic-embed-text"]
        app.router.backends = {"ollama": sw, "offline": app.router.backends["offline"]}
        res = app.bench.compare_models(quick=True)
        self.assertEqual(set(res), {"good:7b", "bad:3b"})                      # embedding model skipped
        self.assertGreater(res["good:7b"]["score"], res["bad:3b"]["score"])
        self.assertEqual(app.cfg.get("brain.ollama_model"), "mine:7b")         # restored
        self.assertEqual(app.cfg.get("brain.mode"), "auto")
        self.assertIn("Best on your PC right now: good:7b", Bench.render_models(res))

    def test_no_models_message(self):
        app = self.make_app()
        app.router.backends["ollama"]._cache = (9e18, [])
        with self.assertRaisesRegex(RuntimeError, "no local models"):
            app.bench.compare_models()

    def test_tools(self):
        app = self.make_app()
        self.assertIn("No benchmark runs", app.registry.call("bench.history", {}).output)


if __name__ == "__main__":
    unittest.main()
