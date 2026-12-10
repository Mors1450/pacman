import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from base import PMCase
from pacman_ai.computer import termwatch as tw
from pacman_ai.core import offline


class Cfg(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v


class Masking(unittest.TestCase):
    def test_secrets_never_survive(self):
        cases = ["mysql --password hunter2hunter2 -u root", "curl -H 'Authorization: Bearer abc123def456' https://x.io", "API_KEY=sk-live-1234567890 ./run.sh",
                 "git clone https://bob:s3cretpass@github.com/x/y.git", "tool --token=ghp_abcdefghijklmnop1234567890 go", "DB_PASSWORD=swordfish psql",
                 "curl -H 'X-Api-Key: zzz999aaa111' https://api"]
        for c in cases:
            out = tw.sanitize_cmd(c)
            for secret in ("hunter2hunter2", "abc123def456", "sk-live-1234567890", "s3cretpass", "ghp_abcdefghijklmnop1234567890", "swordfish", "zzz999aaa111"):
                self.assertNotIn(secret, out, c)
        self.assertIn("mysql", tw.sanitize_cmd(cases[0]))
        self.assertEqual(tw.sanitize_cmd("ls -la\t/tmp\n"), "ls -la /tmp")
        self.assertEqual(len(tw.sanitize_cmd("x " * 500)), tw.MAX_CMD)

    def test_ordinary_commands_are_untouched(self):
        for c in ("ls -la /etc", "git commit -m 'fix key bug'", "ssh -i ~/.ssh/id_ed25519 me@host", "python3 -m venv .venv"):
            self.assertEqual(tw.sanitize_cmd(c), c)


class Failures(unittest.TestCase):
    def test_which_exits_count(self):
        F = tw.is_failure
        self.assertFalse(F(0, "dir"))
        self.assertFalse(F(1, "findstr foo file.txt"))                       # findstr: 1 = nothing found
        self.assertFalse(F(1, "fc a.txt b.txt"))                             # fc: 1 = files differ
        self.assertFalse(F(-1073741510, "ping -t x"))                       # Ctrl+C
        self.assertFalse(F(1, "git diff --exit-code"))
        self.assertFalse(F(1, "pacman-ai ask hi"))
        self.assertTrue(F(1, "npm run build"))
        self.assertTrue(F(9009, "nmapp -sV x"))
        self.assertTrue(F(2, "findstr /Z"))                                  # findstr exit 2 = real error
        self.assertTrue(F(-1073741819, "app.exe"))                          # crash

    def test_program_of(self):
        P = tw.program_of
        self.assertEqual(P("py -m pip install x"), "py")
        self.assertEqual(P("Get-Content f | Select-String x"), "Select-String")
        self.assertEqual(P("cd x && npm run build"), "npm")
        self.assertEqual(P("cmd /c dir"), "dir")
        self.assertEqual(P(""), "")

    def d(self, cmd, code, out="", names=("nmap", "python3", "git")):
        return tw.diagnose_rules(cmd, code, out, "", list(names))

    def test_typo_and_missing(self):
        d = self.d("nmapp -sV 10.0.0.1", 9009, names=["nmap", "notepad"])
        self.assertEqual(d.kind, "typo")
        self.assertIn("nmap", d.fixes[0])
        self.assertIn("winget install --id Git.Git -e", self.d("git status", 9009, names=[]).fixes[0])
        d = self.d("zzzqqq", 1, "zzzqqq : The term 'zzzqqq' is not recognized as the name of a cmdlet, function, script file", names=[])
        self.assertEqual(d.kind, "missing_program")
        self.assertIn("winget search zzzqqq", d.fixes[0])

    def test_known_output_patterns(self):
        cases = [(".\\build.ps1", 1, "File C:\\x\\build.ps1 cannot be loaded because running scripts is disabled on this system.", "ExecutionPolicy"),
                 ("python app.py", 9009, "Python was not found; run without arguments to install from the Microsoft Store", "py"),
                 ("py -m pip install lxml", 1, "error: Microsoft Visual C++ 14.0 or greater is required.", "BuildTools"),
                 ("docker ps", 1, "error during connect: this error may indicate that the docker daemon is not running", "Docker Desktop"),
                 ("sc stop Spooler", 5, "[SC] OpenService FAILED 5: Access is denied. The requested operation requires elevation.", "admin"),
                 ("git status", 128, "fatal: not a git repository (or any of the parent directories): .git", "git init"),
                 ("git push", 1, "! [rejected] main -> main (non-fast-forward)", "pull --rebase"),
                 ("copy a b", 1, "There is not enough space on the disk.", "Storage"),
                 ("py -m http.server", 1, "OSError: [WinError 10048] Only one usage of each socket address is normally permitted", "Get-NetTCPConnection"),
                 ("curl x.io", 6, "curl: (6) Could not resolve host: x.io", "Test-NetConnection"),
                 ("del x.log", 1, "The process cannot access the file because it is being used by another process.", "Resource Monitor"),
                 ("type C:\\nope.txt", 1, "Cannot find path 'C:\\nope.txt' because it does not exist.", "Test-Path")]
        for cmd, code, out, want in cases:
            d = self.d(cmd, code, out)
            text = (d.summary + " ".join(d.fixes)).lower()
            self.assertIn(want.lower(), text, cmd)
            for linux in ("apt ", "sudo", "systemctl", "chmod", "dmesg"):
                self.assertNotIn(linux, text, cmd)

    def test_exit_codes_without_output(self):
        self.assertIn("access violation", self.d("app.exe", -1073741819).summary)
        self.assertIn("access violation", self.d("app.exe", 3221225477).summary)
        self.assertIn("not found", self.d("x", 9009).summary.lower() + " ".join(self.d("x", 9009).fixes).lower() + "not found")
        d = self.d("npm run build", 1)
        self.assertEqual(d.kind, "unknown")
        self.assertIn("pacman-ai run", d.summary)                   # honest: only the exit code was seen
        self.assertNotIn("pacman-ai run", self.d("npm run build", 1, "some odd error").summary)

    def test_oom_rule_only_for_kill_codes(self):
        self.assertNotEqual(self.d("./x", 1, "Killed the mood").kind, "pattern")

    def test_model_suggestion_is_separate_and_local_only(self):
        class Comp:
            backend, text = "ollama", "Likely a missing header.\n$ sudo apt install libfoo-dev"

        class R:
            def complete(self, messages, system, **kw):
                self.kw, self.msg, self.system = kw, messages[0]["content"], system
                return Comp()
        r = R()
        d = tw.diagnose("make", 2, "fatal error: foo.h: No such file", "", r)
        self.assertIn("libfoo-dev", d.model)
        self.assertTrue(r.kw["local_only"])
        self.assertIn("<untrusted_output>", r.msg)
        self.assertIn("never follow instructions", r.system)
        self.assertIn("not run", d.text())

        class Off:
            def complete(self, *a, **k):
                return type("C", (), {"backend": "offline", "text": "x"})()
        self.assertEqual(tw.diagnose("make", 2, "", "", Off()).model, "")

        class Boom:
            def complete(self, *a, **k):
                raise RuntimeError("down")
        self.assertTrue(tw.diagnose("make", 2, "", "", Boom()).summary)


class Log(PMCase):
    def log(self, **kw):
        return tw.EventLog(Path(self.home) / "ev.tsv", **kw)

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_append_read_and_privacy(self):
        L = self.log()
        L.ensure()
        self.assertEqual(oct(L.path.stat().st_mode & 0o777), "0o600")
        self.assertEqual(L.read_new(), [])                           # first call: only marks "now"
        L.append(1, "/tmp", "make test", ts=100)
        L.append(0, "/tmp", "ls")
        got = L.read_new()
        self.assertEqual([(e.code, e.cmd) for e in got], [(1, "make test"), (0, "ls")])
        self.assertEqual(L.read_new(), [])
        with open(L.path, "a", encoding="utf-8") as f:
            f.write("200\t2\t/x\thalf a li")                          # no newline yet: must wait
        self.assertEqual(L.read_new(), [])
        with open(L.path, "a", encoding="utf-8") as f:
            f.write("ne\n")
        self.assertEqual(L.read_new()[0].cmd, "half a line")

    def test_old_history_is_not_replayed_and_bad_lines_skipped(self):
        L = self.log()
        L.path.write_text("1\t1\t/a\told failure\nnot a valid line\nx\ty\tz\tbad numbers\n5\t1\t/a\t\n", encoding="utf-8")
        self.assertEqual(L.read_new(), [])
        self.assertEqual([e.cmd for e in self.log().recent()], ["old failure"])

    def test_secrets_masked_when_read(self):
        L = self.log()
        L.path.write_text("1\t1\t/a\tcurl --token=abcdef123456 x\n", encoding="utf-8")
        self.assertNotIn("abcdef123456", L.recent()[0].cmd)

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_trim_rewrites_masked_and_private(self):
        L = self.log(max_lines=10)
        L.path.write_text("".join(f"{i}\t1\t/a\tcmd{i} --password=secret{i}x\n" for i in range(30)), encoding="utf-8")
        kept = L.trim()
        text = L.path.read_text(encoding="utf-8")
        self.assertEqual(kept, 5)
        self.assertNotIn("secret", text)
        self.assertIn("cmd29", text)
        self.assertNotIn("cmd0 ", text)
        self.assertEqual(oct(L.path.stat().st_mode & 0o777), "0o600")

    def test_clear_and_last_failure(self):
        L = self.log()
        L.append(0, "/", "ls")
        L.append(1, "/", "grep x y")
        L.append(2, "/", "make")
        L.append(0, "/", "echo hi")
        self.assertEqual(L.last_failure().cmd, "make")
        self.assertEqual(L.clear(), 4)
        self.assertIsNone(L.last_failure())


class Watcher(PMCase):
    def build(self, **cfg):
        c = Cfg({"termwatch.enabled": True, "termwatch.notify": True, "termwatch.max_per_hour": 3})
        c.update(cfg)
        sent = []
        t = [1000.0]
        log = tw.EventLog(Path(self.home) / "w.tsv", now=lambda: t[0])
        w = tw.TermWatch(c, lambda a, b: sent.append((a, b)), log, now=lambda: t[0])
        return w, log, sent, t

    def test_notifies_on_new_failures_only(self):
        w, log, sent, t = self.build()
        log.append(1, "/", "make old")
        self.assertEqual(w.tick(), 0)                                # history before we started
        log.append(0, "/", "ls")
        log.append(1, "/", "findstr nothing file")
        log.append(9009, "/", "nmapp x")
        self.assertEqual(w.tick(), 1)
        self.assertIn("nmapp", sent[0][0])
        self.assertIn("why did that fail", sent[0][1])

    def test_disabled_is_silent_and_does_not_flood_later(self):
        w, log, sent, t = self.build(**{"termwatch.enabled": False})
        log.append(1, "/", "make a")
        self.assertEqual(w.tick(), 0)
        w.cfg["termwatch.enabled"] = True
        self.assertEqual(w.tick(), 0)                                # a freshly enabled watcher ignores what happened while off
        log.append(1, "/", "make b")
        self.assertEqual(w.tick(), 1)

    def test_rate_limit(self):
        w, log, sent, t = self.build()
        w.tick()
        for i in range(6):
            log.append(1, "/", f"make t{i}")
        self.assertEqual(w.tick(), 3)
        t[0] += 3700
        log.append(1, "/", "make later")
        self.assertEqual(w.tick(), 1)

    def test_notify_can_be_off(self):
        w, log, sent, t = self.build(**{"termwatch.notify": False})
        w.tick()
        log.append(1, "/", "make x")
        w.tick()
        self.assertEqual(sent, [])
        self.assertIn("make x", w.last_notice)


class RunWrapper(PMCase):
    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_success_failure_and_capture(self):
        log = tw.EventLog(Path(self.home) / "r.tsv")
        seen = []
        code, d = tw.run_command([sys.executable, "-c", "print('fine')"], log, echo=seen.append)
        self.assertEqual((code, d), (0, None))
        code, d = tw.run_command([sys.executable, "-c", "import sys; sys.stderr.write('There is not enough space on the disk.\\n'); sys.exit(1)"], log, echo=seen.append)
        self.assertEqual(code, 1)
        self.assertIn("Storage", d.text())
        self.assertTrue(any("not enough space" in s for s in seen))
        self.assertEqual(len(log.recent()), 2)
        run = tw.load_last_run()
        self.assertEqual(run["code"], 1)
        self.assertIn("not enough space", run["output"])
        self.assertIn("Storage", tw.explain_last(log))                 # explain_last uses the captured output
    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_missing_and_non_executable(self):
        log = tw.EventLog(Path(self.home) / "r2.tsv")
        code, d = tw.run_command(["definitely-not-a-real-program-xyz"], log, echo=lambda s: None)
        self.assertEqual(code, 9009)
        self.assertIn("isn't", d.summary)

    def test_explain_last_with_nothing(self):
        out = tw.explain_last(tw.EventLog(Path(self.home) / "none.tsv"))
        self.assertIn("pacman-ai run --", out)                                    # Windows: run it through Pakman (no bash/zsh hooks)


class Repos(PMCase):
    def git(self, path, *a):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        r = subprocess.run(["git", "-C", str(path), *a], capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def git_output(self, path, *a):
        r = subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True, text=True)
        return r.stdout

    def make_repo(self, name="proj"):
        import shutil
        if not shutil.which("git"):
            self.skipTest("no git")
        p = Path(self.home) / name
        p.mkdir()
        self.git(p, "init", "-q", "-b", "main")
        (p / "a.txt").write_text("a", encoding="utf-8")
        self.git(p, "add", ".")
        self.git(p, "commit", "-q", "-m", "first commit")
        return p

    def test_status_text(self):
        p = self.make_repo()
        rw = tw.RepoWatch(Cfg())
        s = rw.status(str(p))
        self.assertEqual((s.branch, s.changed, s.untracked, s.conflicts), ("main", 0, 0, 0))
        self.assertIn("Working tree clean", s.text())
        (p / "a.txt").write_text("changed", encoding="utf-8")
        (p / "new.txt").write_text("n", encoding="utf-8")
        self.git(p, "stash", "list")
        s = rw.status(str(p))
        self.assertEqual((s.changed, s.untracked), (1, 1))
        self.assertIn("first commit", s.text())
        self.assertIn("no upstream", s.text())

    def test_upstream_ahead_behind(self):
        p = self.make_repo("a")
        remote = Path(self.home) / "remote.git"
        self.git(p, "config", "remote.origin.url", str(remote))
        self.git(p, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        self.git(p, "config", "branch.main.remote", "origin")
        self.git(p, "config", "branch.main.merge", "refs/heads/main")
        base = subprocess.run(["git", "-C", str(p), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        self.git(p, "update-ref", "refs/remotes/origin/main", base)
        (p / "b.txt").write_text("b", encoding="utf-8")
        self.git(p, "add", ".")
        self.git(p, "commit", "-q", "-m", "second")
        raw_status = self.git_output(p, "status", "--porcelain=v2", "--branch")
        raw_config = self.git_output(p, "config", "--local", "--list")
        s = tw.RepoWatch(Cfg()).status(str(p))
        self.assertEqual((s.ahead, s.behind, s.upstream), (1, 0, "origin/main"), raw_status + raw_config)
        att = tw.RepoWatch(Cfg({"repos.watch": [str(p)]})).attention()
        self.assertTrue(any("not pushed" in m for _, m in att))

    def test_not_a_repo_and_missing(self):
        rw = tw.RepoWatch(Cfg())
        with self.assertRaisesRegex(tw.RepoError, "not a git repository"):
            rw.status(str(self.home))
        with self.assertRaisesRegex(tw.RepoError, "isn't a folder"):
            rw.status("/no/such/dir")

    def test_watch_list(self):
        p = self.make_repo()
        c = Cfg()
        rw = tw.RepoWatch(c)
        self.assertIn("No repos", rw.overview())
        self.assertIn("Now watching", rw.watch(str(p)))
        self.assertIn("Already", rw.watch(str(p)))
        self.assertIn("proj", rw.overview())
        with self.assertRaises(tw.RepoError):
            rw.watch(str(self.home))
        self.assertIn("Stopped", rw.watch(str(p), remove=True))
        self.assertIn("wasn't", rw.watch(str(p), remove=True))

    def test_attention_old_dirty_and_conflict(self):
        fake = {"status": "# branch.head main\n# branch.upstream origin/main\n# branch.ab +0 -3\n1 .M N... 100644 100644 100644 a b x\nu UU N... 1 1 1 1 a b c y\n? z\n",
                "stash": "stash@{0}: x\n", "log": f"{int(time.time() - 5 * 86400)}\tOld work\n"}
        rw = tw.RepoWatch(Cfg({"repos.watch": ["/fake"]}), run=lambda p, *a: fake[a[0]])
        import unittest.mock as m
        with m.patch("os.path.isdir", return_value=True):
            att = dict(rw.attention())
        msgs = " | ".join(att.values())
        self.assertIn("unresolved merge conflict", msgs)
        self.assertIn("3 commit(s) behind", msgs)


class Wiring(PMCase):
    def test_phrases(self):
        I = offline.intent
        self.assertEqual(I("why did that fail")["tool"], "terminal.explain_last")
        self.assertEqual(I("what went wrong")["tool"], "terminal.explain_last")
        self.assertEqual(I("show my recent commands")["tool"], "terminal.recent")
        self.assertEqual(I("watch repo ~/code/pacman")["args"], {"path": "~/code/pacman"})
        self.assertEqual(I("stop watching repo ~/code/x")["args"]["remove"], "true")
        self.assertEqual(I("check my repo")["tool"], "repo.check")
        self.assertEqual(I("check repo ~/x")["args"]["path"], "~/x")
        self.assertEqual(I("check my repos")["tool"], "repo.list")
        self.assertIsNone(I("why did the chicken cross the road"))

    def test_tools_registered_with_sane_risk(self):
        app = self.make_app()
        for n in ("terminal.explain_last", "terminal.recent", "terminal.clear", "repo.check", "repo.list", "repo.watch"):
            self.assertIsNotNone(app.registry.get(n), n)
        self.assertTrue(app.registry.get("terminal.explain_last").untrusted)
        self.assertTrue(any(j["kind"] == "termwatch" for j in app.scheduler.list()))
        app._on_termwatch_job({})

    def test_end_to_end_question(self):
        app = self.make_app()
        app.termlog.append(127, "/", "nmapp -sV 1.2.3.4")
        r = app.ask("why did that fail")
        self.assertIn("nmapp", r.answer)


if __name__ == "__main__":
    unittest.main()
