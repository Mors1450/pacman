"""Blueprint 224: a code job never writes a secret into project files. A round that would ADD an API key, token, private
key or a value held in Pakman's Vault is refused before any file of that round is written. Model replies are SCRIPTED
(labelled fakes); the files and the sandbox runs are real."""
from pathlib import Path

from base import PMCase

from pacman_ai.util import new_secrets, register_secret, secret_kinds

TEST = ("import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add\nclass T(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n")
KEY = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3"


class Kinds(PMCase):
    def test_kinds_never_values(self):
        self.assertEqual(secret_kinds(f"OPENAI = '{KEY}'"), ["an API key (sk-...)"])
        self.assertEqual(secret_kinds("token = 'ghp_" + "x" * 36 + "'"), ["a GitHub token"])
        self.assertEqual(secret_kinds("k = 'sk-ant-" + "a" * 30 + "'"), ["an Anthropic API key"])
        self.assertEqual(secret_kinds("nothing here = 'sk-short'"), [])
        self.assertEqual(new_secrets(f"x = '{KEY}'", f"x = '{KEY}'\ny = 1"), [])      # already there: not new
        self.assertEqual(new_secrets("", f"x = '{KEY}'"), ["an API key (sk-...)"])

    def test_vault_values_count(self):
        from pacman_ai import util
        register_secret("my-telegram-bot-token-123")
        self.addCleanup(util._SECRETS.discard, "my-telegram-bot-token-123")
        self.assertIn("a value from your Vault", secret_kinds("BOT = 'my-telegram-bot-token-123'"))


class CodeJob(PMCase):
    def test_round_with_a_key_is_refused_and_nothing_written(self):
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "leaky"
        self.script(app, [{"files": {"calc.py": f"API_KEY = '{KEY}'\ndef add(a, b):\n    return a + b\n",
                                     "tests/test_calc.py": TEST}}])
        out = app.code_agent.run("write add", str(root))
        self.assertIn("would have put a secret into calc.py (an API key (sk-...))", out)
        self.assertIn("I wrote nothing in that round", out)
        self.assertNotIn(KEY, out)
        self.assertFalse((root / "calc.py").exists())
        self.assertFalse((root / "tests" / "test_calc.py").exists())            # the whole round, not just the leaky file
        ev = [e for e in app.audit.tail(30) if e.get("kind") == "code_agent_secret_refused"]
        self.assertTrue(ev)
        self.assertNotIn(KEY, str(ev))

    def test_reading_the_key_from_the_environment_is_fine(self):
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "clean"
        self.script(app, [{"files": {"calc.py": "import os\nAPI_KEY = os.environ.get('OPENAI_API_KEY', '')\n"
                                                "def add(a, b):\n    return a + b\n", "tests/test_calc.py": TEST}}])
        out = app.code_agent.run("write add", str(root))
        self.assertIn("Built it in 1 round(s)", out)
