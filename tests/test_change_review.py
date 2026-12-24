"""Pre-commit change review (blueprint 215) on REAL temporary git repositories: files and lines, and rule-based risk flags."""
import shutil
import subprocess
import unittest
from pathlib import Path

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.dev import changereview as CR


class RepoCase(PMCase):
    def repo(self, files):
        root = Path(self.home) / "repo"
        root.mkdir()
        g = lambda *a: subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)   # noqa: E731
        g("init", "-q")
        g("config", "user.email", "t@example.invalid")
        g("config", "user.name", "Test")
        for p, text in files.items():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(text, encoding="utf-8")
        g("add", "-A")
        g("commit", "-q", "-m", "start")
        return root


@unittest.skipUnless(shutil.which("git"), "git is needed")
class ChangeReview(RepoCase):
    def test_no_changes_and_not_a_repo(self):
        root = self.repo({"a.py": "x = 1\n"})
        self.assertIn("no uncommitted changes", CR.review(root))
        plain = Path(self.home) / "plain"
        plain.mkdir()
        self.assertIn("isn't a git repository", CR.review(plain))

    def test_secret_security_code_and_missing_tests_are_flagged(self):
        root = self.repo({"app.py": "x = 1\n", "security/guard.py": "ok = True\n", "tests/test_app.py": "\n".join(["assert True"] * 8) + "\n"})
        (root / "app.py").write_text("x = 2\nKEY = 'AKIA" + "ABCDEFGHIJKLMNOP'\n", encoding="utf-8")
        (root / "security" / "guard.py").write_text("ok = False\n", encoding="utf-8")
        out = CR.review(root)
        self.assertIn("Risk: HIGH", out)
        self.assertIn("secret-looking text", out)
        self.assertIn("security/guard.py", out.split("security, permission")[1])
        self.assertIn("2 code file(s) changed but no test changed", out)
        self.assertNotIn("AKIA", out)                               # the secret itself is never repeated

    def test_deleted_tests_new_files_and_a_clean_small_change(self):
        root = self.repo({"calc.py": "def add(a, b):\n    return a + b\n", "tests/test_calc.py": "\n".join(["assert 1"] * 10) + "\n"})
        (root / "tests" / "test_calc.py").unlink()
        (root / "notes.md").write_text("hello\nworld\n", encoding="utf-8")
        out = CR.review(root)
        self.assertIn("Risk: MEDIUM", out)
        self.assertIn("tests deleted or shrunk: tests/test_calc.py", out)
        self.assertIn("notes.md (new)  +2 -0", out)
        root2 = Path(self.home) / "repo"
        shutil.rmtree(root2)
        root = self.repo({"calc.py": "def add(a, b):\n    return a + b\n", "tests/test_calc.py": "assert 1\n"})
        (root / "calc.py").write_text("def add(a, b):\n    return b + a\n", encoding="utf-8")
        (root / "tests" / "test_calc.py").write_text("assert 1\nassert 2\n", encoding="utf-8")
        out = CR.review(root)
        self.assertIn("Risk: LOW", out)
        self.assertIn("No risk flags", out)

    def test_phrases(self):
        for q, name in (("review my changes", ""), ("review the changes in my calc project", "calc"), ("is it safe to commit", ""),
                        ("what did i change in pakman", "pakman")):
            self.assertEqual(offline.intent(q), {"tool": "project.changes", "args": {"name": name}}, q)


@unittest.skipUnless(shutil.which("git"), "git is needed")
class Handoff(RepoCase):
    def test_phrases(self):
        for q, name in (("write a handoff for my calc project", "calc"), ("where did i leave off with pakman", "pakman"),
                        ("make handoff notes", "")):
            self.assertEqual(offline.intent(q), {"tool": "project.handoff", "args": {"name": name}}, q)

    def test_handoff_lists_history_uncommitted_backlog_and_checks(self):
        app = self.make_app()
        root = self.repo({"calc.py": "def add(a, b):\n    return a + b  # TODO: types\n", "tests/test_calc.py": "assert 1\n"})
        (root / "calc.py").write_text("def add(a, b):\n    return b + a\n", encoding="utf-8")
        app.backlog.add(str(root), "add subtract")
        out = CR.handoff(root, app.backlog)
        self.assertIn("# Handoff: repo", out)
        self.assertIn("no upstream branch", out)
        self.assertIn(" start", out.split("## Recent commits")[1])
        self.assertIn("1 file(s) changed", out)
        self.assertIn("[proposed] add subtract", out)
        self.assertIn("Tests: ", out)
