"""Guards against whole classes of bug that unit tests of features miss: crashes in rarely-run commands, silently overwritten config, undefined names."""
import ast, contextlib, io, os, sys, unittest
from pathlib import Path
from base import PMCase
from undefined_names import undefined_names

PKG = Path(__file__).resolve().parent.parent / "pacman_ai"


def run_cli(argv):
    from pacman_ai import cli
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return code or 0, out.getvalue(), err.getvalue()


class NoUndefinedNames(unittest.TestCase):
    def test_every_module(self):
        problems = [f"{p.relative_to(PKG.parent)}:{ln} {scope}: '{n}'" for p in sorted(PKG.rglob("*.py")) for scope, n, ln in undefined_names(p)]
        self.assertEqual(problems, [], "undefined names (would raise NameError at runtime):\n" + "\n".join(problems))

    def test_detector_catches_the_doctor_bug(self):
        import tempfile
        f = Path(tempfile.mkdtemp()) / "x.py"
        f.write_text("def doctor():\n    return v.engine()\n", encoding="utf-8")
        self.assertEqual([n for _, n, _ in undefined_names(f)], ["v"])


class ConfigDefaults(PMCase):
    def test_no_duplicate_keys_anywhere_in_defaults(self):
        tree = ast.parse((PKG / "config.py").read_text(encoding="utf-8"))
        dupes = []

        def walk(node, path=""):
            if isinstance(node, ast.Dict):
                seen = set()
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant):
                        if k.value in seen:
                            dupes.append(f"{path}.{k.value}".lstrip("."))
                        seen.add(k.value)
                        walk(v, f"{path}.{k.value}")
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "DEFAULTS" for t in n.targets):
                walk(n.value)
        self.assertEqual(dupes, [], "duplicate keys: the later one silently overwrites the earlier")

    def test_learning_settings_all_survive(self):
        app = self.make_app()
        for key, want in (("learning.auto_reflect", True), ("learning.reflect_min_steps", 1), ("learning.auto_skills", True), ("learning.record_traces", True), ("learning.interests", []),
                          ("learning.web.enabled", True), ("learning.web.max_topics_per_day", 6), ("learning.web.use_goals", False)):
            self.assertEqual(app.cfg.get(key, "MISSING"), want, key)
        self.assertFalse(app.cfg.get("evolve.auto_apply"))                 # owner decision 2026-12-18: fixes wait for approval
        self.assertFalse(app.cfg.get("brain.auto_download"))               # no model download without consent
        self.assertTrue(app.cfg.get("selftrain.enabled"))

    def test_user_config_merges_without_dropping_siblings(self):
        app = self.make_app()
        app.cfg.set("learning.web.max_topics_per_day", 2)
        app2 = self.make_app()
        self.assertEqual(app2.cfg.get("learning.web.max_topics_per_day"), 2)
        self.assertEqual(app2.cfg.get("learning.web.enabled"), True)
        self.assertEqual(app2.cfg.get("learning.auto_reflect"), True)

    def test_every_default_section_reachable(self):
        from pacman_ai.config import DEFAULTS
        app = self.make_app()
        for section in DEFAULTS:
            self.assertIsNot(app.cfg.get(section, None), None, section)


class CliSmoke(PMCase):
    def test_doctor_runs_to_the_end(self):
        code, out, err = run_cli(["doctor"])
        self.assertNotIn("Traceback", out + err)
        self.assertIn("Voice:", out)
        self.assertIn("voice output", out)
        self.assertEqual(code, 0)

    def test_safe_commands_run_cleanly(self):
        for argv in (["status"], ["tools"], ["plugins", "list"], ["perm", "list"], ["audit", "verify"], ["backup", "list"], ["goals"], ["config", "show"],
                     ["selftest", "--no-hardware"], ["briefing"]):
            code, out, err = run_cli(argv)
            self.assertNotIn("Traceback", out + err, argv)
            self.assertIn(code, (0, 1), argv)

    def test_every_subcommand_has_working_help(self):
        from pacman_ai import cli
        parser = cli.build_parser()
        names = [a for a in parser._subparsers._group_actions[0].choices]
        self.assertGreater(len(names), 25)
        for n in names:
            code, out, err = run_cli([n, "--help"])
            self.assertEqual(code, 0, n)
            self.assertNotIn("Traceback", out + err, n)


if __name__ == "__main__":
    unittest.main()
