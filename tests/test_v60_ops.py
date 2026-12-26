import io
import json
import os
import stat
import tarfile
import time
import unittest
import zipfile
from pathlib import Path

from base import PMCase
from pacman_ai.core import friendly
from pacman_ai.dev import fullbackup, service, updater
from pacman_ai.security import hardening as H


def make_zip(path, version="9.9.9", files=None, root="pacman/"):
    files = files or {}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(root + "pacman_ai/__init__.py", f'__version__ = "{version}"\n')
        for k, v in files.items():
            z.writestr(root + k, v)


class Updates(PMCase):
    def setUp(self):
        super().setUp()
        self.t = Path(self.home) / "inst"
        (self.t / "pacman_ai").mkdir(parents=True)
        (self.t / "pacman_ai/__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
        (self.t / "pacman_ai/mod.py").write_text("X = 1\n", encoding="utf-8")
        self.pts = Path(self.home) / "pts"
        self.pts.mkdir()
        self.zip = Path(self.home) / "new.zip"

    def up(self, ok=True, **kw):
        calls = []

        def smoke(root):
            calls.append(str(root))
            return (ok(root) if callable(ok) else ok), "detail"
        u = updater.Updater(self.t, self.pts, smoke=smoke, **kw)
        u.calls = calls
        return u

    def test_inspect_rejects_bad_zips(self):
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("../evil.py", "x")
            z.writestr("pacman/pacman_ai/__init__.py", '__version__="1"')
        with self.assertRaises(updater.UpdateError):
            updater.inspect_zip(self.zip)
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("readme.txt", "no code")
        with self.assertRaisesRegex(updater.UpdateError, "doesn't contain Pakman"):
            updater.inspect_zip(self.zip)
        self.zip.write_bytes(b"not a zip")
        with self.assertRaisesRegex(updater.UpdateError, "valid zip"):
            updater.inspect_zip(self.zip)
        with zipfile.ZipFile(self.zip, "w") as z:
            zi = zipfile.ZipInfo("pacman/link")
            zi.external_attr = (0o120777 << 16)
            z.writestr(zi, "/etc/passwd")
            z.writestr("pacman/pacman_ai/__init__.py", '__version__="1"')
        with self.assertRaisesRegex(updater.UpdateError, "symbolic link"):
            updater.inspect_zip(self.zip)

    def test_version_compare(self):
        self.assertGreater(updater.vkey("3.10.0"), updater.vkey("3.9.9"))
        self.assertEqual(updater.vkey("junk"), (0,))

    def test_successful_update_swaps_code_and_keeps_rollback(self):
        (self.t / "tests").mkdir()
        (self.t / "tests/test_old.py").write_text("OLD = 1\n", encoding="utf-8")
        (self.t / "README.md").write_text("old readme", encoding="utf-8")
        make_zip(self.zip, "2.0.0", {"pacman_ai/mod.py": "X = 2\n", "tests/test_new.py": "NEW = 1\n", "README.md": "new readme",
                                     "install.sh": "#!/bin/sh\n", "notes/ignored.txt": "x"})
        res = self.up().apply(self.zip, say=lambda m: None)
        self.assertEqual(res["to"], "2.0.0")
        self.assertEqual((self.t / "pacman_ai/mod.py").read_text(encoding="utf-8"), "X = 2\n")
        self.assertTrue((self.t / "tests/test_new.py").exists())            # docs, tests and installer follow the code now
        self.assertFalse((self.t / "tests/test_old.py").exists())
        self.assertEqual((self.t / "README.md").read_text(encoding="utf-8"), "new readme")
        self.assertTrue(os.access(self.t / "install.sh", os.X_OK))
        self.assertFalse((self.t / "notes").exists())                       # but arbitrary folders in a zip are not
        self.assertFalse((self.t / "pacman_ai.__old").exists())
        pts = self.up().list_points()
        self.assertEqual(pts[0]["version"], "1.0.0")
        u = self.up()
        u.rollback(say=lambda m: None)
        self.assertEqual((self.t / "pacman_ai/mod.py").read_text(encoding="utf-8"), "X = 1\n")
        self.assertEqual((self.t / "README.md").read_text(encoding="utf-8"), "old readme")
        self.assertTrue((self.t / "tests/test_old.py").exists())
        self.assertFalse((self.t / "tests/test_new.py").exists())

    def test_a_broken_test_file_does_not_block_an_update(self):
        make_zip(self.zip, "2.0.0", {"pacman_ai/mod.py": "X = 2\n", "tests/test_bad.py": "boom("})
        self.assertEqual(self.up().apply(self.zip, say=lambda m: None)["to"], "2.0.0")

    def test_failed_smoke_never_installs(self):
        make_zip(self.zip, "2.0.0", {"pacman_ai/mod.py": "X = 2\n"})
        with self.assertRaisesRegex(updater.UpdateError, "did NOT install"):
            self.up(ok=False).apply(self.zip, say=lambda m: None)
        self.assertEqual((self.t / "pacman_ai/mod.py").read_text(encoding="utf-8"), "X = 1\n")

    def test_failure_after_install_rolls_back(self):
        make_zip(self.zip, "2.0.0", {"pacman_ai/mod.py": "X = 2\n"})
        u = self.up(ok=lambda root: str(root) != str(self.t))              # passes in staging, fails once installed
        with self.assertRaisesRegex(updater.UpdateError, "rolled back"):
            u.apply(self.zip, say=lambda m: None)
        self.assertEqual((self.t / "pacman_ai/mod.py").read_text(encoding="utf-8"), "X = 1\n")

    def test_syntax_error_caught_before_anything(self):
        make_zip(self.zip, "2.0.0", {"pacman_ai/mod.py": "def (:\n"})
        u = self.up()
        with self.assertRaisesRegex(updater.UpdateError, "syntax error"):
            u.apply(self.zip, say=lambda m: None)
        self.assertEqual(u.calls, [])                                       # never even reached the smoke test

    def test_same_or_older_version_refused(self):
        make_zip(self.zip, "1.0.0")
        with self.assertRaisesRegex(updater.UpdateError, "allow-downgrade"):
            self.up().apply(self.zip, say=lambda m: None)
        make_zip(self.zip, "0.5.0")
        self.up().apply(self.zip, allow_downgrade=True, say=lambda m: None)
        self.assertIn("0.5.0", (self.t / "pacman_ai/__init__.py").read_text(encoding="utf-8"))

    def test_rollback_with_nothing_saved(self):
        with self.assertRaisesRegex(updater.UpdateError, "no rollback points"):
            self.up().rollback()

    def test_keeps_only_a_few_points(self):
        for i in range(8):
            self.up()._save_point()
            time.sleep(0.01)
        self.assertLessEqual(len(self.up().list_points()), updater.KEEP_POINTS)

    def test_real_smoke_test_runs_current_code(self):
        ok, detail = updater._smoke(Path(__file__).resolve().parent.parent)
        self.assertTrue(ok, detail)


class FullBackup(PMCase):
    def fill(self):
        h = Path(self.home)
        (h / "config.json").write_text('{"a":1}', encoding="utf-8")
        (h / "vault.enc").write_bytes(b"ENCRYPTED")
        (h / "notes").mkdir()
        (h / "notes/n.txt").write_text("remember this", encoding="utf-8")
        (h / "ESTOP").write_text("x", encoding="utf-8")
        (h / "hud_token").write_text("secret", encoding="utf-8")
        (h / "backups").mkdir()
        (h / "backups/old.tar").write_text("skip me", encoding="utf-8")
        (h / "voices").mkdir()
        (h / "voices/big.onnx").write_text("voice", encoding="utf-8")
        import sqlite3
        c = sqlite3.connect(h / "pacman.db")
        c.execute("create table t(x)"); c.execute("insert into t values ('kept')"); c.commit(); c.close()
        return h

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_roundtrip_and_exclusions(self):
        h = self.fill()
        out, m = fullbackup.export(Path(self.home) / "o.pmbak")
        names = set(m["files"])
        self.assertEqual(names, {"config.json", "vault.enc", "notes/n.txt", "pacman.db"})
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        for f in ("config.json", "notes/n.txt", "pacman.db"):
            (h / f).unlink()
        res = fullbackup.restore(out)
        self.assertEqual((h / "notes/n.txt").read_text(encoding="utf-8"), "remember this")
        self.assertEqual((h / "config.json").read_text(encoding="utf-8"), '{"a":1}')
        import sqlite3
        self.assertEqual(sqlite3.connect(h / "pacman.db").execute("select x from t").fetchone()[0], "kept")
        self.assertTrue((h / "ESTOP").exists())                              # never touched by a restore
        self.assertTrue(res["undo_point"] and Path(res["undo_point"]).exists())

    def test_voices_optional(self):
        self.fill()
        _, m = fullbackup.export(Path(self.home) / "v.pmbak", include_voices=True)
        self.assertIn("voices/big.onnx", m["files"])

    def test_password(self):
        self.fill()
        out, m = fullbackup.export(Path(self.home) / "p.pmbak", password="correct horse")
        self.assertTrue(m["encrypted"])
        self.assertTrue(out.read_bytes().startswith(fullbackup.MAGIC))
        with self.assertRaisesRegex(fullbackup.BackupError, "password-protected"):
            fullbackup.inspect(out)
        with self.assertRaisesRegex(fullbackup.BackupError, "wrong password"):
            fullbackup.inspect(out, "nope")
        self.assertEqual(fullbackup.inspect(out, "correct horse")["files"], 4)
        self.assertNotIn(b"remember", out.read_bytes())

    def test_corruption_and_tamper_detected_before_writing(self):
        h = self.fill()
        out, _ = fullbackup.export(Path(self.home) / "c.pmbak")
        raw = io.BytesIO(out.read_bytes())
        # rebuild the archive with one file altered but the manifest unchanged
        with tarfile.open(fileobj=raw, mode="r:gz") as tar:
            members = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        members["home/notes/n.txt"] = b"TAMPERED"
        bad = io.BytesIO()
        with tarfile.open(fileobj=bad, mode="w:gz") as tar:
            for k, v in members.items():
                ti = tarfile.TarInfo(k); ti.size = len(v)
                tar.addfile(ti, io.BytesIO(v))
        tampered = Path(self.home) / "t.pmbak"
        tampered.write_bytes(bad.getvalue())
        (h / "notes/n.txt").write_text("current", encoding="utf-8")
        with self.assertRaisesRegex(fullbackup.BackupError, "checksum"):
            fullbackup.restore(tampered)
        self.assertEqual((h / "notes/n.txt").read_text(encoding="utf-8"), "current")
        garbage = Path(self.home) / "g.pmbak"
        garbage.write_bytes(b"hello")
        with self.assertRaisesRegex(fullbackup.BackupError, "doesn't look like"):
            fullbackup.restore(garbage)

    def test_path_traversal_rejected(self):
        evil = io.BytesIO()
        with tarfile.open(fileobj=evil, mode="w:gz") as tar:
            for name, data in (("manifest.json", json.dumps({"files": {"../x": "0"}}).encode()), ("home/../x", b"1")):
                ti = tarfile.TarInfo(name); ti.size = len(data)
                tar.addfile(ti, io.BytesIO(data))
        p = Path(self.home) / "e.pmbak"
        p.write_bytes(evil.getvalue())
        with self.assertRaisesRegex(fullbackup.BackupError, "unsafe"):
            fullbackup.restore(p)

    def test_refuses_while_running_unless_forced_and_dry_run(self):
        self.fill()
        out, _ = fullbackup.export(Path(self.home) / "r.pmbak")
        with self.assertRaisesRegex(fullbackup.BackupError, "running"):
            fullbackup.restore(out, running=True)
        self.assertTrue(fullbackup.restore(out, dry_run=True)["dry_run"])
        fullbackup.restore(out, running=True, force=True)


class Friendly(unittest.TestCase):
    def test_common_errors(self):
        cases = {
            "ConnectionRefusedError: [Errno 111] Connection refused to localhost:11434": "ollama_down",
            "model 'llama3.1:8b' not found, try pulling it first": "model_missing",
            "ModuleNotFoundError: No module named 'psutil'": "missing_module",
            "FileNotFoundError: [Errno 2] No such file or directory: 'tesseract'": "missing_program",
            "OSError: [Errno 28] No space left on device": "disk_full",
            "sqlite3.OperationalError: database is locked": "db_locked",
            "PermissionError: [Errno 13] Permission denied: 'C:\\Windows\\x'": "permission",
            "URLError: <urlopen error [Errno -2] Name or service not known>": "offline",
            "HTTP 401 unauthorized invalid x-api-key": "bad_key",
            "HTTP 429 rate limit": "rate_limit",
            "OSError: [Errno 98] Address already in use": "port_busy",
            "OSError: [WinError 10048] Only one usage of each socket address is normally permitted": "port_busy",
            "OSError: [WinError 740] The requested operation requires elevation": "admin",
            "DENIED by Guardian: blocked": "guardian",
            "json.decoder.JSONDecodeError: Expecting value": "bad_json",
            "something nobody has seen before": "unknown",
        }
        for text, kind in cases.items():
            self.assertEqual(friendly.explain(text).kind, kind, text)

    def test_offers_are_safe_and_specific(self):
        self.assertEqual(friendly.explain("No module named 'psutil'").fixes, ["py -m pip install psutil"])
        self.assertEqual(friendly.explain("'tesseract' is not recognized ... not found").offer, "winget install --id UB-Mannheim.TesseractOCR -e")
        self.assertEqual(friendly.explain("OSError: [WinError 740] The requested operation requires elevation").kind, "admin")
        self.assertEqual(friendly.explain("[Errno 11001] getaddrinfo failed").kind, "offline")
        for text in ("No module named 'psutil'", "xdotool: command not found", "Permission denied", "database is locked"):
            self.assertNotRegex(friendly.explain(text).text(), r"\bapt\b|sudo|systemctl|chown")       # Windows only
        self.assertEqual(friendly.explain("model 'qwen2.5:7b' not found").offer, "ollama pull qwen2.5:7b")
        for text in ("anything", "database is locked", "Permission denied"):
            self.assertNotIn("rm ", friendly.explain(text).text())

    def test_hint_stays_silent_when_unsure(self):
        self.assertEqual(friendly.hint("ValueError: bad thing"), "")
        self.assertIn("psutil", friendly.hint("No module named 'psutil'"))

    def test_failed_tool_gets_a_hint(self):
        from base import PMCase as _  # noqa: F401


class ToolHints(PMCase):
    def test_registry_appends_hint(self):
        from pacman_ai.ext.registry import CallContext, Tool
        app = self.make_app()
        app.registry.register(Tool("zz.boom", "x", {}, lambda: (_ for _ in ()).throw(ModuleNotFoundError("No module named 'psutil'")), 0, "zz", False))
        from base import AlwaysYes
        r = app.registry.call("zz.boom", {}, CallContext(approver=AlwaysYes()))
        self.assertFalse(r.ok)
        self.assertIn("hint:", r.output)
        self.assertIn("py -m pip install psutil", r.output)


class Hardening(PMCase):
    def test_scan_source_rules(self):
        src = '''
import os, subprocess, pickle, yaml, requests
eval("1")
os.system("ls")
subprocess.run("ls", shell=True)
subprocess.run(["ls"], shell=False)
pickle.loads(b"")
yaml.load("a")
yaml.load("a", Loader=yaml.SafeLoader)
requests.get("http://x", verify=False)
key = "sk-ant-abcdefghijklmnopqrstuvwxyz"
'''
        rules = sorted(f["rule"] for f in H.scan_source(src))
        self.assertEqual(rules, ["eval-exec", "hardcoded-secret", "os-system", "shell-true", "tls-off", "unsafe-deserialize", "yaml-load"])
        self.assertEqual(H.scan_source("x = ="), [{"rule": "syntax", "severity": "high", "line": 1, "message": "does not even parse: invalid syntax", "file": "<src>"}])

    def test_code_scan_accept_flow(self):
        root = Path(self.home) / "code"
        root.mkdir()
        (root / "a.py").write_text("import os\nos.system('ls')\n", encoding="utf-8")
        cs = H.CodeScan([root], Path(self.home) / "acc.json")
        found, hidden = cs.scan()
        self.assertEqual((len(found), hidden), (1, 0))
        self.assertEqual(cs.accept_all(), 1)
        self.assertEqual(cs.scan(), ([], 1))
        (root / "a.py").write_text("import os\nos.system('rm -rf x')\n", encoding="utf-8")           # a different line is NEW again
        self.assertEqual(len(cs.scan()[0]), 1)

    def test_pacman_itself_is_clean(self):
        found, _ = H.CodeScan().scan("high")
        self.assertEqual(found, [], found)

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_integrity(self):
        root = Path(self.home) / "pk"
        root.mkdir()
        (root / "a.py").write_text("1", encoding="utf-8")
        (root / "b.py").write_text("2", encoding="utf-8")
        (root / "__pycache__").mkdir()
        (root / "__pycache__/c.py").write_text("ignored", encoding="utf-8")
        i = H.Integrity([root], Path(self.home) / "i.json")
        self.assertEqual(i.check()["status"], "no_baseline")
        i.baseline()
        self.assertEqual(stat.S_IMODE((Path(self.home) / "i.json").stat().st_mode), 0o600)
        self.assertEqual(i.check()["status"], "ok")
        (root / "a.py").write_text("tampered", encoding="utf-8")
        (root / "d.py").write_text("new", encoding="utf-8")
        (root / "b.py").unlink()
        r = i.check()
        self.assertEqual((r["modified"], r["added"], r["removed"]), (["pk/a.py"], ["pk/d.py"], ["pk/b.py"]))
        (Path(self.home) / "i.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(i.check()["status"], "damaged")

    def test_dependency_lookup(self):
        def post(url, payload):
            return {"results": [{"vulns": [{"id": "GHSA-1"}]}, {}]}
        out = H.check_dependencies(post, {"badpkg": "1.0", "goodpkg": "2.0"})
        self.assertEqual([f["package"] for f in out], ["badpkg"])
        self.assertIn("GHSA-1", out[0]["message"])
        clean = H.check_dependencies(lambda u, p: {"results": [{}]}, {"x": "1"})
        self.assertEqual(clean[0]["severity"], "info")

        def offline(url, payload):
            raise OSError("no net")
        self.assertIn("couldn't reach", H.check_dependencies(offline, {"x": "1"})[0]["message"])

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_permissions(self):
        h = Path(self.home) / "ph"
        h.mkdir()
        os.chmod(h, 0o755)
        (h / "vault.enc").write_text("x", encoding="utf-8")
        os.chmod(h / "vault.enc", 0o644)
        (h / "config.json").write_text("{}", encoding="utf-8")
        os.chmod(h / "config.json", 0o600)
        out = H.check_permissions(h)
        self.assertEqual(sorted((f["severity"], f["message"].split()[0]) for f in out), [("high", "vault.enc"), ("medium", str(h))])

    @__import__("unittest").skipIf(__import__("os").name == "nt", "POSIX file permission bits do not exist on Windows")
    def test_database_is_private(self):
        app = self.make_app()
        self.assertEqual(stat.S_IMODE(os.stat(app.db.path).st_mode), 0o600)

    def test_settings_and_ports(self):
        class C(dict):
            def get(self, k, d=None):
                return super().get(k, d)
        out = H.check_settings(C({"phone.allow_high": True, "phone.enabled": True, "phone.chat_ids": []}))
        self.assertEqual(sorted(f["severity"] for f in out), ["low", "medium"])
        # real Windows output formats: netstat -ano -p TCP, tasklist /FO CSV /NH
        netstat = ("\nActive Connections\n\n  Proto  Local Address          Foreign Address        State           PID\n"
                   "  TCP    127.0.0.1:8765         0.0.0.0:0              LISTENING       1\n"
                   "  TCP    0.0.0.0:9999           0.0.0.0:0              LISTENING       2\n"
                   "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       3\n"
                   "  TCP    [::]:9998              [::]:0                 LISTENING       4\n")
        tasks = '"Pakman.exe","1","Console","1","90,000 K"\n"python.exe","2","Console","1","30,000 K"\n"svchost.exe","3","Services","0","9,000 K"\n"pythonw.exe","4","Console","1","20,000 K"\n'
        found = H.check_ports(lambda a: type("R", (), {"stdout": netstat if a[0] == "netstat" else tasks}))
        self.assertEqual([f["port"] for f in found], ["0.0.0.0:9999", "[::]:9998"])

    def test_updates_check(self):
        import datetime as dt
        now = dt.datetime(2026, 12, 21).timestamp()
        d = {"wu_mode": "Manual", "paused_until": "", "reboot": True, "last_hotfix": "2026-09-01",
             "history": [{"title": "KB1", "date": "2026-09-01", "result": 2}, {"title": "KB2", "date": "2026-12-01", "result": 4}]}
        found = {f["message"]: f["severity"] for f in H.check_updates(lambda: d, now)}
        self.assertEqual(sorted(found.values()), ["low", "medium", "medium"])        # restart pending, 111 days old, 1 failed
        self.assertEqual(H.check_updates(lambda: {"wu_mode": "Disabled"}, now)[0]["severity"], "high")
        self.assertEqual(H.check_updates(lambda: {}, now), [])                         # no answer from Windows: no guess

    def test_full_pass_never_raises_and_sorts(self):
        app = self.make_app()
        sp = app.securitypass
        sp.integrity.roots = [Path(self.home)]
        broken = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        sp.code.scan = broken
        out = sp.run(deps=False, system=False)
        self.assertTrue(any("couldn't run" in f["message"] for f in out))
        self.assertEqual([f["severity"] for f in out], sorted((f["severity"] for f in out), key=lambda s: H.SEV_ORDER[s]))
        self.assertIn("serious", H.render(out))

    def test_daily_job_baselines_then_alerts(self):
        app = self.make_app()
        root = Path(self.home) / "pk2"
        root.mkdir()
        (root / "a.py").write_text("1", encoding="utf-8")
        app.securitypass.integrity = H.Integrity([root], Path(self.home) / "i2.json")
        app._on_integrity_job({})
        self.assertEqual(app.securitypass.integrity.check()["status"], "ok")
        (root / "a.py").write_text("2", encoding="utf-8")
        app._on_integrity_job({})
        self.assertTrue(any("own files changed" in a["message"] for a in app.security.alerts(True, 20)))


if __name__ == "__main__":
    unittest.main()
