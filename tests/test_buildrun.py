"""Building a project and its installer with verified output (blueprint 212). Fake sandbox (labelled MOCK) for the logic;
RealWindowsBuild runs a real build.ps1 through Pakman's real sandbox on Windows."""
import json
import os
import shutil
import tempfile
import time
import types
import unittest
from pathlib import Path

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.dev import buildrun as B
from pacman_ai.ext.registry import CallContext


class FakeSandbox:                                    # MOCK sandbox: "runs" a build by writing what it would write
    def __init__(self, write=None, rc=0, timed_out=False, out="ok"):
        self.write, self.rc, self.timed_out, self.out, self.calls = write, rc, timed_out, out, []

    def run(self, argv, timeout=20, network=False, cwd=None, rw=None, mem_mb=None, env=None, ro=None):
        self.calls.append({"argv": argv, "network": network, "cwd": cwd, "rw": rw, "timeout": timeout})
        if self.write:
            for rel, data in self.write.items():
                f = Path(cwd) / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(data)
        return types.SimpleNamespace(rc=self.rc, stdout=self.out, stderr="", timed_out=self.timed_out, mode="fake", secs=0.1,
                                     ok=self.rc == 0 and not self.timed_out)


def which(name):
    return f"C:\\tools\\{name}.exe"


class Log:
    def __init__(self):
        self.rows = {}

    def record(self, root, kind, arts, commit, dirty, now=None):
        self.rows[str(root)] = {"commit_id": commit, "dirty": int(dirty), "kind": kind, "at": now or time.time(), "artifacts": json.dumps(arts)}

    def last(self, root):
        return self.rows.get(str(root))


class Logic(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def git(self, head="c1", diff="", dirty=""):
        def g(root, *args):
            if args[:2] == ("rev-parse", "HEAD"):
                return head
            if args[0] == "diff" and len(args) == 4:
                return diff
            if args[0] == "diff":
                return dirty
            if args[0] == "status":
                return dirty
            return ""
        return g

    def test_detects_existing_builds_only(self):
        self.assertEqual(B.detect(self.root, which), [])
        (self.root / "package.json").write_text(json.dumps({"scripts": {"build": "vite build", "test": "x"}}))
        (self.root / "Cargo.toml").write_text("[package]\nname='x'\n")
        (self.root / "windows").mkdir()
        (self.root / "windows" / "build.ps1").write_text("echo hi")
        (self.root / "setup.iss").write_text("[Setup]\n")
        kinds = [b["kind"] for b in B.detect(self.root, which)]
        self.assertEqual(kinds[:3], ["PowerShell windows/build.ps1", "npm run build", "cargo build --release"])
        self.assertTrue(kinds[-1].startswith("Inno Setup setup.iss"))
        no_tools = B.detect(self.root, lambda n: None)
        self.assertEqual([b["kind"] for b in no_tools if not b["installer"]], ["PowerShell windows/build.ps1"])

    def test_verified_build_is_recorded(self):
        (self.root / "package.json").write_text(json.dumps({"scripts": {"build": "x"}}))
        sb, log = FakeSandbox(write={"dist/app.js": b"x" * 4096}), Log()
        out = B.run(sb, str(self.root), log, which=which, git=self.git())
        self.assertIn("npm run build: built and verified - 1 new or updated file(s)", out)
        self.assertIn("dist/app.js (4 KB)", out)
        self.assertFalse(sb.calls[0]["network"])
        self.assertEqual(sb.calls[0]["rw"], [str(self.root.resolve())])
        self.assertEqual(log.last(self.root.resolve())["commit_id"], "c1")
        need, why = B.needs_build(self.root.resolve(), log, git=self.git())
        self.assertFalse(need, why)
        need, why = B.needs_build(self.root.resolve(), log, git=self.git(head="c2", diff="src/main.ts\ndocs/notes.md"))
        self.assertTrue(need)
        self.assertIn("src/main.ts", why)
        self.assertNotIn("docs/notes.md", why)
        self.assertFalse(B.needs_build(self.root.resolve(), log, git=self.git(head="c2", diff="docs/a.md\ntests/test_x.py"))[0])
        self.assertTrue(B.needs_build(self.root.resolve(), log, git=self.git(dirty="windows/setup.iss"))[0])

    def test_exit_zero_without_output_is_not_verified(self):
        (self.root / "package.json").write_text(json.dumps({"scripts": {"build": "x"}}))
        (self.root / "dist").mkdir()
        old = self.root / "dist" / "old.js"
        old.write_text("x")
        os.utime(old, (time.time() - 3600, time.time() - 3600))       # stale output doesn't count
        log = Log()
        out = B.run(FakeSandbox(), str(self.root), log, which=which, git=self.git())
        self.assertIn("NOT verified", out)
        self.assertEqual(log.rows, {})
        self.assertTrue(B.needs_build(self.root.resolve(), log, git=self.git())[0])

    def test_failures_and_missing(self):
        (self.root / "package.json").write_text(json.dumps({"scripts": {"build": "x"}}))
        out = B.run(FakeSandbox(rc=2, out="error TS2304: Cannot find name 'foo'"), str(self.root), Log(), which=which, git=self.git())
        self.assertIn("FAILED (exit 2)", out)
        self.assertIn("Cannot find name", out)
        self.assertIn("TIMED OUT", B.run(FakeSandbox(timed_out=True), str(self.root), Log(), which=which, git=self.git()))
        self.assertIn("no Inno Setup", B.run(FakeSandbox(), str(self.root), Log(), installer=True, which=which, git=self.git()))
        empty = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty, True)
        self.assertIn("didn't find a build", B.run(FakeSandbox(), str(empty), Log(), which=which))

    def test_installer_step(self):
        (self.root / "package.json").write_text(json.dumps({"scripts": {"build": "x"}}))
        (self.root / "app.iss").write_text("[Setup]\n")
        sb = FakeSandbox(write={"dist/app.js": b"x", "Output/AppSetup.exe": b"MZ" * 4000})
        with unittest.mock.patch.object(B, "_iscc", return_value="C:\\Inno\\ISCC.exe"):
            out = B.run(sb, str(self.root), Log(), installer=True, which=which, git=self.git())
        self.assertEqual([c["argv"][0] for c in sb.calls], ["npm", "C:\\Inno\\ISCC.exe"])
        self.assertIn("Inno Setup app.iss: built and verified", out)
        self.assertIn("Output/AppSetup.exe", out)
        with unittest.mock.patch.object(B, "_iscc", return_value=""):
            out = B.run(FakeSandbox(write={"dist/app.js": b"x"}), str(self.root), Log(), installer=True, which=which, git=self.git())
        self.assertIn("skipped, Inno Setup (ISCC.exe) isn't installed", out)

    def test_routing(self):
        cases = {"build my project": ("project.build", {"name": "", "installer": "false"}),
                 "build my project and the installer": ("project.build", {"name": "", "installer": "true"}),
                 "make an installer for pakman": ("project.build", {"name": "pakman", "installer": "true"}),
                 "do i need to rebuild": ("project.needs_build", {"name": ""})}
        for text, (tool, args) in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), (tool, args), text)
        self.assertEqual(offline.intent("build me a website")["tool"], "site.build")


class Registered(PMCase):
    def test_build_asks(self):
        app = self.make_app()
        self.assertEqual(app.registry.get("project.build").risk({"name": "x"})[0], 3)
        self.assertEqual(app.registry.get("project.needs_build").risk, 0)


@unittest.skipUnless(os.name == "nt", "real PowerShell build through Pakman's Windows sandbox")
class RealWindowsBuild(PMCase):
    def test_real_build_ps1(self):
        app = self.make_app()
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / "build.ps1").write_text("New-Item -ItemType Directory -Force dist | Out-Null\n"
                                        "Set-Content -Path dist\\app.js -Value 'console.log(42)'\n"
                                        "Compress-Archive -Path dist\\app.js -DestinationPath dist\\app.zip -Force\n", encoding="utf-8")
        out = B.run(app.sandbox, str(root), B.BuildLog(app.db))
        print("\nREAL BUILD:\n" + out)
        self.assertIn("built and verified", out)
        self.assertIn("dist/app.zip", out)
        self.assertTrue((root / "dist" / "app.zip").is_file())
        self.assertIsNotNone(B.BuildLog(app.db).last(root.resolve()))


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
