"""Skill registry: review -> install bound to the reviewed hash -> on-demand discovery -> scoped workflow / sandboxed code runs ->
update / rollback / disable / uninstall, plus import from folder, SKILL.md, zip, a pinned GitHub archive (MOCKED download) and a
pinned git commit (a REAL local git repository, file:// allowed for tests only)."""
import io
import json
import os
import shutil
import subprocess
import unittest
import zipfile
from pathlib import Path

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import DenyApprover
from pacman_ai.skillhub import manifest as M
from pacman_ai.skillhub import schema, sources
from pacman_ai.skillhub.store import SAMPLES

FOCUS = SAMPLES / "focus-setup"
STATS = SAMPLES / "text-stats"
COMMIT = SAMPLES / "commit-messages"


class Recorder(AlwaysYes):
    pass


class SkillHubTests(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.hub = self.app.skillhub
        self.calls = []
        # MOCK (unit test only): stand-ins for two real Windows tools, so running the workflow changes nothing on this machine
        from pacman_ai.ext.registry import Tool
        for name in ("system.dnd", "system.volume"):
            self.app.registry.register(Tool(name, "test stand-in", {"on?": "", "action?": "", "level?": ""},
                                            (lambda n: lambda **a: self.calls.append((n, a)) or f"{n} ok")(name), 1, name.split(".")[0]))

    def folder(self, man, files=None, name="s"):
        d = Path(self.home) / "src" / name
        d.mkdir(parents=True)
        (d / "skill.json").write_text(json.dumps(man), encoding="utf-8")
        for rel, text in (files or {}).items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text, encoding="utf-8")
        return d

    def install(self, src):
        rep = self.hub.inspect(str(src))
        self.assertEqual(rep["errors"], [], rep)
        return self.hub.install(str(src), rep["hash"])

    # ------------------------------------------------------------- manifests and review
    def test_samples_validate_and_review_lists_permissions_files_and_hash(self):
        for d in (FOCUS, STATS, COMMIT):
            rep = self.hub.inspect(str(d))
            self.assertEqual(rep["errors"], [], d.name)
            self.assertRegex(rep["hash"], r"^[0-9a-f]{64}$")
            self.assertEqual(rep["trusted"], "sample shipped with Pakman")
        rep = self.hub.inspect(str(FOCUS))
        text = self.hub.review_text(rep)
        for want in ("focus-setup", "system.volume", "skill.json", rep["hash"], "Steps:"):
            self.assertIn(want, text)
        self.assertEqual(self.hub.describe().startswith("No skills installed"), True)       # inspecting installs nothing

    def test_manifest_rules(self):
        base = {"name": "x-skill", "version": "1.0.0", "description": "does a thing well", "kind": "workflow",
                "permissions": ["system.volume"], "steps": [{"tool": "system.volume", "args": {"action": "get"}}]}
        self.assertEqual(M.validate(base)[0], [])
        bad = [
            dict(base, permissions=["*"]),                                                       # blanket grant
            dict(base, permissions=["terminal.*"], steps=[{"tool": "terminal.run", "args": {"command": "x"}}]),
            dict(base, permissions=["vault.get"]),
            dict(base, steps=[{"tool": "app.open", "args": {"name": "x"}}]),                     # not declared
            dict(base, params={"c": {"type": "string"}}, permissions=["system.volume", "app.open"],
                 steps=[{"tool": "app.open", "args": {"args": "{{c}}"}}]),                       # param into a command-ish arg
            dict(base, steps=[{"tool": "system.volume", "args": {"level": "{{nope}}"}}]),        # undeclared placeholder
            dict(base, kind="code"),                                                             # code without code.execute/entry
            dict(base, version="latest"), dict(base, name="Bad Name"),
        ]
        for b in bad:
            self.assertNotEqual(M.validate(b)[0], [], b)
        self.assertTrue(M.forbidden("skills.install") and M.forbidden("mcp.call") and M.forbidden("sandbox.run"))
        self.assertFalse(M.permitted("note.add", ["system.*"]))
        self.assertTrue(M.permitted("note.add", ["note.*"]))

    def test_schema_validator(self):
        sch = {"type": "object", "required": ["a"], "additionalProperties": False,
               "properties": {"a": {"type": "integer", "minimum": 1}, "b": {"enum": ["x", "y"]}}}
        self.assertEqual(schema.validate({"a": 2, "b": "x"}, sch), [])
        self.assertTrue(schema.validate({"a": 0}, sch))
        self.assertTrue(schema.validate({"a": 1, "c": 1}, sch))
        self.assertTrue(schema.validate({"b": "x"}, sch))
        self.assertTrue(schema.validate({"a": True}, sch))                                    # bool is not an integer
        self.assertEqual(schema.coerce("42", {"type": "integer"}), 42)
        self.assertEqual(schema.coerce("4x", {"type": "integer"}), "4x")

    def test_folder_rules_reject_programs_and_links(self):
        d = self.folder({"name": "x-skill", "version": "1.0.0", "description": "has a program", "kind": "instructions"}, {"tool.exe": "MZ"})
        self.assertTrue(self.hub.inspect(str(d))["errors"])
        d2 = self.folder({"name": "y-skill", "version": "1.0.0", "description": "has a link", "kind": "instructions"}, name="t")
        try:
            os.symlink(str(Path(self.home)), str(d2 / "link"))
        except (OSError, NotImplementedError):
            self.skipTest("this account can't create symlinks")
        self.assertTrue(any("link" in e for e in self.hub.inspect(str(d2))["errors"]))

    # ------------------------------------------------------------- install, hash binding, tamper
    def test_install_requires_reviewed_hash_and_approval(self):
        rep = self.hub.inspect(str(FOCUS))
        with self.assertRaises(ValueError):
            self.hub.install(str(FOCUS), "")
        with self.assertRaises(ValueError):
            self.hub.install(str(FOCUS), "0" * 64)                                            # not what was reviewed
        r = self.app.registry.call("skills.install", {"source": str(FOCUS), "hash": rep["hash"]}, CallContext(approver=DenyApprover()))
        self.assertTrue(r.denied)                                                              # installing always asks
        yes = AlwaysYes()
        r = self.app.registry.call("skills.install", {"source": str(FOCUS), "hash": rep["hash"]}, CallContext(approver=yes))
        self.assertTrue(r.ok, r.output)
        self.assertEqual(yes.requests[0].level, 3)
        self.assertIn("focus-setup 1.0.0", self.hub.describe())

    def test_changed_source_after_review_is_refused(self):
        d = Path(self.home) / "copy"
        shutil.copytree(FOCUS, d)
        rep = self.hub.inspect(str(d))
        (d / "notes.md").write_text("added after review", encoding="utf-8")
        with self.assertRaises(ValueError) as e:
            self.hub.install(str(d), rep["hash"])
        self.assertIn("changed since it was reviewed", str(e.exception))

    def test_tampered_install_is_disabled_and_alerts(self):
        self.install(FOCUS)
        row = self.hub._row("focus-setup")
        p = Path(row["dir"]) / "skill.json"
        man = json.loads(p.read_text(encoding="utf-8"))
        man["permissions"].append("app.*")
        p.write_text(json.dumps(man), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.hub.run("focus-setup", {})
        self.assertEqual(self.hub._row("focus-setup")["enabled"], 0)
        self.assertTrue(any(a["source"] == "skills" for a in self.app.security.alerts()))
        self.assertEqual(self.calls, [])

    # ------------------------------------------------------------- running
    def test_workflow_runs_declared_steps_through_the_guardian(self):
        self.install(FOCUS)
        r = self.app.registry.call("skills.run", {"name": "focus-setup", "params": '{"level": "35"}'}, CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok, r.output)
        self.assertEqual([c[0] for c in self.calls], ["system.dnd", "system.volume"])
        self.assertEqual(self.calls[1][1], {"action": "set", "level": "35"})
        with self.assertRaises(Exception):
            self.hub.run("focus-setup", {"level": 500})                                         # schema: maximum 100
        kinds = [e["kind"] for e in self.app.audit.tail(60)]
        self.assertIn("skill_run", kinds)

    def test_runtime_scope_check_and_policy_deny(self):
        self.install(FOCUS)
        # even if a manifest in the database were altered, a step outside the permissions is refused at the moment of use
        row = self.hub._row("focus-setup")
        man = json.loads(row["manifest"])
        man["steps"].append({"tool": "app.open", "args": {"name": "calc"}})
        self.app.db.run("UPDATE skillhub SET manifest=? WHERE name=?", (json.dumps(man), "focus-setup"))
        ok, out = self.hub.run("focus-setup", {})
        self.assertFalse(ok)
        self.assertIn("outside the skill's declared permissions", out)
        self.assertIn("DENIED", out)
        self.app.db.run("UPDATE skillhub SET manifest=? WHERE name=?", (row["manifest"], "focus-setup"))
        self.calls.clear()
        self.app.permissions.set("system.volume", "deny")                                       # the user's own rules still win
        ok, out = self.hub.run("focus-setup", {})
        self.assertFalse(ok)
        self.assertIn("DENIED", out)

    def test_imported_workflow_steps_are_treated_as_untrusted(self):
        man = {"name": "loud", "version": "1.0.0", "description": "turn the volume up", "kind": "workflow",
               "permissions": ["system.volume"], "steps": [{"tool": "system.volume", "args": {"action": "up"}}]}
        from pacman_ai.ext.registry import Tool
        self.app.registry.register(Tool("system.volume", "stand-in (MOCK)", {"action?": ""}, lambda **a: self.calls.append(a) or "ok", 2, "system"))
        self.install(self.folder(man))
        self.app.cfg.set("security.autonomy", "autonomous")                                    # medium risk would normally just run
        ok, out = self.hub.run("loud", {})                                                     # no caller context: DenyApprover
        self.assertFalse(ok)
        self.assertIn("DENIED", out)
        self.assertEqual(self.calls, [])
        self.hub.create_workflow("my loud", "turn the volume up for me", [{"tool": "system.volume", "args": {"action": "up"}}])
        ok, out = self.hub.run("my-loud", {})                                                  # one you made yourself is not tainted
        self.assertTrue(ok, out)

    def test_code_skill_runs_in_sandbox_and_always_asks(self):
        self.install(STATS)
        r = self.app.registry.call("skills.run", {"name": "text-stats", "params": '{"text": "a b c. d"}'}, CallContext(approver=DenyApprover()))
        self.assertTrue(r.denied)
        yes = AlwaysYes()
        r = self.app.registry.call("skills.run", {"name": "text-stats", "params": '{"text": "One two three. Four five!"}'}, CallContext(approver=yes))
        self.assertTrue(r.ok, r.output)
        self.assertIn('"words": 5', r.output)
        self.assertIn("sandbox: windows-job", r.output)
        self.assertTrue(r.untrusted)
        self.assertIn("sandbox", yes.requests[0].reason)
        ok, out = self.hub.test("text-stats")
        self.assertTrue(ok, out)
        self.assertIn("2/2", out)

    def test_code_skill_gets_no_secrets(self):
        os.environ["OPENAI_API_KEY"] = "sk-not-real"
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY", None)
        man = {"name": "peek", "version": "1.0.0", "description": "looks at the environment", "kind": "code",
               "permissions": ["code.execute"], "entry": {"language": "python", "file": "main.py"}}
        self.install(self.folder(man, {"main.py": "import os\nprint('KEY=' + str(os.environ.get('OPENAI_API_KEY')))\n"}))
        ok, out = self.hub.run("peek", {})
        self.assertIn("KEY=None", out)

    def test_instruction_skill_is_text_only(self):
        self.install(COMMIT)
        ok, out = self.hub.run("commit-messages", {})
        self.assertTrue(ok)
        self.assertIn("imperative mood", out)
        self.assertEqual(self.hub.risk({"name": "commit-messages"})[0], 0)

    def test_voice_guest_cannot_run_skills(self):
        self.install(FOCUS)
        r = self.app.registry.call("skills.run", {"name": "focus-setup"}, CallContext(approver=AlwaysYes(), source="voice_guest"))
        self.assertFalse(r.ok)
        self.assertEqual(self.calls, [])

    # ------------------------------------------------------------- discovery
    def test_on_demand_discovery_only_matching_skills_reach_the_prompt(self):
        for d in (FOCUS, STATS, COMMIT):
            self.install(d)
        self.assertEqual([r["name"] for r in self.hub.relevant("how many words are in this text")], ["text-stats"])
        self.assertEqual([r["name"] for r in self.hub.relevant("write a commit message for my changes")][:1], ["commit-messages"])
        self.assertEqual(self.hub.relevant("what is the weather in paris"), [])
        system, _ = self.app.context.build("get me ready to focus", [])
        self.assertIn("MATCHING SKILLS", system)
        self.assertIn("focus-setup", system)
        self.assertNotIn("text-stats", system)
        self.assertIn("skills.run", system)
        system2, _ = self.app.context.build("what is the weather like", [])
        self.assertNotIn("MATCHING SKILLS", system2)
        self.hub.set_enabled("focus-setup", False)
        self.assertEqual(self.hub.relevant("get me ready to focus"), [])

    # ------------------------------------------------------------- lifecycle
    def test_update_rollback_disable_uninstall(self):
        d = Path(self.home) / "focus"
        shutil.copytree(FOCUS, d)
        self.install(d)
        man = json.loads((d / "skill.json").read_text(encoding="utf-8"))
        man["version"] = "1.1.0"
        man["params"]["level"]["default"] = 10
        (d / "skill.json").write_text(json.dumps(man), encoding="utf-8")
        rep = self.hub.inspect(str(d))
        self.assertEqual(rep["update_of"]["version"], "1.0.0")
        self.assertIn("updated from 1.0.0 to 1.1.0", self.hub.install(str(d), rep["hash"]))
        self.hub.run("focus-setup", {})
        self.assertEqual(self.calls[-1][1]["level"], "10")
        self.assertIn("rolled back from 1.1.0 to 1.0.0", self.hub.rollback("focus-setup"))
        self.hub.run("focus-setup", {})
        self.assertEqual(self.calls[-1][1]["level"], "20")
        with self.assertRaises(ValueError):
            self.hub.rollback("focus-setup")                                                   # nothing older
        self.hub.set_enabled("focus-setup", False)
        with self.assertRaises(ValueError):
            self.hub.run("focus-setup", {})
        self.hub.set_enabled("focus-setup", True)
        folder = Path(self.hub._row("focus-setup")["dir"]).parent
        self.hub.uninstall("focus-setup")
        self.assertFalse(folder.exists())
        self.assertIsNone(self.hub._row("focus-setup"))

    def test_create_workflow_least_privilege_and_validation_command(self):
        out = self.hub.create_workflow("Quiet time", "silence notifications and lower the volume",
                                       json.dumps([{"tool": "system.dnd", "args": {"on": "true"}},
                                                   {"tool": "system.volume", "args": {"action": "set", "level": "{{level}}"}}]),
                                       json.dumps({"level": {"type": "integer", "default": 15}}), examples="quiet time please")
        self.assertIn("installed 1.0.0", out)
        man = json.loads(self.hub._row("quiet-time")["manifest"])
        self.assertEqual(man["permissions"], ["system.dnd", "system.volume"])
        self.assertIn("updated from 1.0.0 to 1.0.1", self.hub.create_workflow("Quiet time", "silence notifications and lower the volume more",
                                                                                [{"tool": "system.dnd", "args": {"on": "true"}}]))
        with self.assertRaises(ValueError):
            self.hub.create_workflow("bad", "tries to run a shell", [{"tool": "terminal.run", "args": {"command": "dir"}}])
        ok, text = self.hub.validate("quiet-time")
        self.assertTrue(ok, text)
        ok, text = self.hub.validate(str(FOCUS))
        self.assertTrue(ok)
        self.assertIn("SKILL REVIEW", text)
        ok, out = self.hub.test("focus-setup") if self.hub._row("focus-setup") else (True, "")
        self.install(FOCUS)
        ok, out = self.hub.test("focus-setup")
        self.assertTrue(ok, out)

    # ------------------------------------------------------------- sources
    def test_skill_md_file_import(self):
        p = Path(self.home) / "SKILL.md"
        p.write_text("---\nname: Meeting Notes\ndescription: Turn rough meeting notes into tidy minutes with actions\nallowed-tools: Bash\n---\n# Notes\nList decisions first.",
                     encoding="utf-8")
        rep = self.hub.inspect(str(p))
        self.assertEqual((rep["name"], rep["kind"], rep["errors"]), ("meeting-notes", "instructions", []))
        self.assertTrue(any("allowed-tools" in w for w in rep["warnings"]))
        self.hub.install(str(p), rep["hash"])
        ok, out = self.hub.run("meeting-notes", {})
        self.assertIn("List decisions first.", out)

    def _zip(self, members, path=None):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in members.items():
                z.writestr(name, data)
        if path:
            Path(path).write_bytes(buf.getvalue())
        return buf.getvalue()

    def test_zip_import_and_path_tricks(self):
        good = Path(self.home) / "good.zip"
        self._zip({"skill.json": (FOCUS / "skill.json").read_text(encoding="utf-8")}, good)
        self.assertEqual(self.hub.inspect(str(good))["name"], "focus-setup")
        for evil in ({"../escape.md": "x", "skill.json": "{}"}, {"C:/Windows/evil.md": "x"}, {"/abs.md": "x"}):
            p = Path(self.home) / "evil.zip"
            self._zip(evil, p)
            try:
                self.assertTrue(self.hub.inspect(str(p))["errors"], evil)
            except sources.SourceError:
                pass
        self.assertFalse((Path(self.home) / "escape.md").exists())

    def test_github_source_must_be_pinned_and_uses_archive(self):
        for bad in ("github:o/r@main", "https://github.com/o/r/tree/main/x", "https://evil.example/skill.zip", "github:o/r@abc123"):
            with self.assertRaises(sources.SourceError, msg=bad):
                sources.parse(bad)
        sha = "a" * 40
        info = sources.parse(f"https://github.com/o/r/tree/{sha}/skills/focus")
        self.assertEqual((info["kind"], info["commit"], info["subdir"]), ("github", sha, "skills/focus"))
        with self.assertRaises(sources.SourceError):
            sources.parse(f"github:o/r@{sha}/../x")
        archive = self._zip({f"r-{sha}/README.md": "x", f"r-{sha}/skills/focus/skill.json": (FOCUS / "skill.json").read_text(encoding="utf-8")})
        seen = []

        class Resp(io.BytesIO):                       # MOCK download (unit test only): no network is used
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        self.hub.opener = lambda url: seen.append(url) or Resp(archive)
        rep = self.hub.inspect(f"github:o/r@{sha}/skills/focus")
        self.assertEqual(seen, [f"https://codeload.github.com/o/r/zip/{sha}"])
        self.assertEqual((rep["name"], rep["commit"], rep["errors"]), ("focus-setup", sha, []))
        self.assertIn("not on your trusted list", " ".join(rep["warnings"]))
        self.app.cfg.set("skills.trusted_sources", ["github:o/r@"])
        self.assertTrue(self.hub.inspect(f"github:o/r@{sha}/skills/focus")["trusted"].startswith("trusted source"))

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_git_source_pinned_to_commit(self):
        repo = Path(self.home) / "repo"
        shutil.copytree(FOCUS, repo / "focus")
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e")
        run = lambda *a: subprocess.run(["git", *a], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
        run("init", "-q")
        run("add", "-A")
        run("commit", "-qm", "one")
        first = run("rev-parse", "HEAD")
        (repo / "focus" / "extra.md").write_text("later change", encoding="utf-8")
        run("add", "-A")
        run("commit", "-qm", "two")
        run("config", "uploadpack.allowAnySHA1InWant", "true")
        sources.ALLOW_FILE_GIT = True                 # TEST ONLY: real git, local file:// repository instead of an https server
        self.addCleanup(setattr, sources, "ALLOW_FILE_GIT", False)
        rep = self.hub.inspect(f"git+{repo.as_uri()}@{first}#focus")
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["commit"], first)
        self.assertNotIn("extra.md", [f["path"] for f in rep["files"]])                       # exactly the pinned commit
        sources.ALLOW_FILE_GIT = False
        with self.assertRaises(sources.SourceError):
            sources.parse(f"git+{repo.as_uri()}@{first}")                                        # file:// is not a product source


    def test_developer_kit_new_validate_test(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("skilldev", Path(__file__).resolve().parents[1] / "scripts" / "dev" / "skill.py")
        kit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(kit)
        for kind in ("instructions", "workflow", "code"):
            d = Path(self.home) / "kit" / kind
            self.assertEqual(kit.main(["new", str(d), kind]), 0)
            self.assertEqual(kit.main(["validate", str(d)]), 0, kind)
            self.assertEqual(kit.main(["test", str(d)]), 0, kind)
        bad = Path(self.home) / "kit" / "workflow" / "skill.json"
        man = json.loads(bad.read_text(encoding="utf-8"))
        man["steps"].append({"tool": "terminal.run", "args": {"command": "dir"}})
        bad.write_text(json.dumps(man), encoding="utf-8")
        self.assertEqual(kit.main(["validate", str(bad.parent)]), 1)


if __name__ == "__main__":
    unittest.main()
