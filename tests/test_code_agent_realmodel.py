"""A REAL local model fixes small real projects with failing tests (owner priority 4, blueprint 10.0).

Runs only when PAKMAN_REAL_MODEL names a local Ollama model (the CI job `real-model-agents`). Nothing is scripted: the code
agent shows the model the project and the REAL failing test output, writes what it returns, re-runs the tests, and reports
with a diff. The outcome is then checked INDEPENDENTLY of the agent's own report:
  * the ORIGINAL test files are byte-for-byte unchanged (a 'fix' that edits the tests doesn't count), and
  * the original tests pass when this harness runs them itself, in a fresh process.
Tasks: (1) a one-line bug, (2) a missing function to implement from its tests, (3) a bug that spans two files.
The result is REPORTED (k of n). The test fails only when the harness breaks, or the pass count is below
PAKMAN_REAL_CODE_MIN (default 0: report only - a CPU model's code swings from run to run)."""
import hashlib
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from base import PMCase

MODEL = os.environ.get("PAKMAN_REAL_MODEL", "")
T = "import sys, unittest\nsys.path.insert(0, '.')\n"
TASKS = [
    ("one-line bug", "The tests fail. Find the bug in calc.py and fix it so the tests pass.",
     {"calc.py": "def add(a, b):\n    return a - b\n\n\ndef double(x):\n    return x * 2\n",
      "tests/test_calc.py": T + "from calc import add, double\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n"
                            "        self.assertEqual(add(2, 3), 5)\n        self.assertEqual(add(-1, 1), 0)\n\n"
                            "    def test_double(self):\n        self.assertEqual(double(4), 8)\n"}),
    ("implement from tests", "Implement slugify in text.py so the tests pass.",
     {"text.py": "def slugify(s):\n    \"\"\"Lower-case words joined by single hyphens; punctuation dropped.\"\"\"\n    raise NotImplementedError\n",
      "tests/test_text.py": T + "from text import slugify\n\n\nclass T(unittest.TestCase):\n    def test_slugify(self):\n"
                            "        self.assertEqual(slugify('Hello World!'), 'hello-world')\n"
                            "        self.assertEqual(slugify('  A  B '), 'a-b')\n        self.assertEqual(slugify('Rock & Roll'), 'rock-roll')\n"}),
    ("two-file bug", "The tests fail. Fix the code (prices.py and/or cart.py) so the cart total is right.",
     {"prices.py": "PRICES = {'tea': 250, 'cake': 400}  # pence\n\n\ndef price(item):\n    return PRICES[item] / 10\n",
      "cart.py": "from prices import price\n\n\ndef total(items):\n    \"\"\"Total in pounds.\"\"\"\n    return round(sum(price(i) for i in items), 2)\n",
      "tests/test_cart.py": T + "from cart import total\n\n\nclass T(unittest.TestCase):\n    def test_total(self):\n"
                            "        self.assertEqual(total(['tea', 'cake']), 6.5)\n        self.assertEqual(total([]), 0)\n"}),
]


def digest(root: Path, rels) -> dict:
    return {r: hashlib.sha256((root / r).read_bytes()).hexdigest() for r in rels}


@unittest.skipUnless(MODEL, "a real local model (PAKMAN_REAL_MODEL)")
class RealModelFixesCode(PMCase):
    def test_small_projects_with_failing_tests(self):
        app = self.make_app()
        app.cfg.set("brain.preferred_provider", "ollama")
        app.cfg.set("brain.ollama_model", MODEL)
        app.cfg.set("brain.ollama_url", os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434"))
        probe = app.router.complete([{"role": "user", "content": "Reply with the word ok."}], "Reply briefly.", max_tokens=5)
        if getattr(probe, "backend", "offline") == "offline":
            self.skipTest(f"Ollama model {MODEL} not reachable")
        py = sys.executable.replace("\\", "/")
        wins = 0
        for name, spec, files in TASKS:
            root = Path(tempfile.mkdtemp(prefix="pm-code-", dir=str(Path(self.home))))
            for rel, text in files.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
            tests = [r for r in files if r.startswith("tests/")]
            before = digest(root, tests)
            t0 = time.time()
            try:
                out = app.code_agent.run(spec, str(root), test_cmd=f"{py} -m unittest discover -s tests -q", rounds=3, fix_only=True,
                                         timeout=60)
            except Exception as e:  # noqa: BLE001 - a crash is a FAIL with its reason, and the run goes on
                out = f"error: {type(e).__name__}: {e}"
            kept = digest(root, tests) == before                  # independent check 1: the tests were not touched
            res = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], cwd=root,
                                 capture_output=True, text=True, timeout=60)
            ok = kept and res.returncode == 0                       # independent check 2: they pass, run by THIS harness
            wins += ok
            claimed = "Built it in" in out
            print(f"[CODE {'PASS' if ok else 'FAIL'}] {name}: {time.time() - t0:5.1f}s tests_kept={kept} "
                  f"tests_pass={res.returncode == 0} agent_claimed_success={claimed}")
            print(("    " + "\n    ".join(out.splitlines()[:14])).encode("ascii", "replace").decode())   # a cp1252 console
            if claimed and not ok:
                self.fail(f"{name}: the agent said it was done but the independent check disagrees")   # never a false 'done'
            if ok:
                self.assertIn("WHAT CHANGED (diff):", out)                                              # and it shows the change
        print(f"REAL-MODEL CODE ({MODEL}, CPU): {wins}/{len(TASKS)} projects fixed, tests untouched, checked independently")
        self.assertGreaterEqual(wins, int(os.environ.get("PAKMAN_REAL_CODE_MIN", "0")))


if __name__ == "__main__":
    unittest.main()
