"""GitHub Actions status for a project (blueprint 213). Replies are shaped like the real REST API (trimmed). RealGithub reads
this repository's own public runs from the Windows CI runner."""
import os
import subprocess
import unittest
import urllib.request
from pathlib import Path

from pacman_ai.core import offline
from pacman_ai.dev import ci

HEAD = "a" * 40
OLD = "b" * 40


def git_for(remote="https://github.com/Mors1450/demo.git", branch="feature/x", head=HEAD):
    def g(folder, *args):
        return {("remote", "get-url", "origin"): remote, ("rev-parse", "--abbrev-ref", "HEAD"): branch,
                ("rev-parse", "HEAD"): head}.get(args, "")
    return g


def run(n, sha, conclusion, status="completed", rid=None):
    return {"id": rid or n, "run_number": n, "name": "Windows build", "head_sha": sha, "status": status, "conclusion": conclusion,
            "updated_at": "2026-12-24T18:01:02Z", "html_url": f"https://github.com/Mors1450/demo/actions/runs/{rid or n}"}


def job(name, conclusion, labels=("windows-latest",), step=None, status="completed", jid=7):
    steps = [{"name": "Checkout", "conclusion": "success"}] + ([{"name": step, "conclusion": "failure"}] if step else [])
    return {"id": jid, "name": name, "status": status, "conclusion": conclusion, "labels": list(labels), "steps": steps}


class Http:
    def __init__(self, runs, jobs, log="2026-12-24T18:00:00.1234567Z line one\n2026-12-24T18:00:01Z FAILED test_x\n"):
        self.runs, self.jobs, self.log, self.calls = runs, jobs, log, []

    def __call__(self, method, url, token):
        self.calls.append((method, url, token))
        if url.endswith("/logs"):
            return self.log
        if "/jobs?" in url:
            return {"jobs": self.jobs}
        if "/rerun-failed-jobs" in url:
            return {}
        return {"workflow_runs": self.runs}


class Vault(dict):
    def get(self, k, d=""):
        return super().get(k, d)


class Status(unittest.TestCase):
    def test_failed_windows_job_and_step(self):
        http = Http([run(12, HEAD, "failure")], [job("build", "success"), job("full-suite", "failure", step="Run tests", jid=9),
                                                  job("lint", "success", labels=("ubuntu-latest",))])
        out = ci.status(".", Vault(), git_for(), http)
        self.assertIn("Mors1450/demo (feature/x): 'Windows build' run #12 FAILED", out)
        self.assertIn("Windows jobs: 1 of 2 passed.", out)
        self.assertIn("full-suite failure at step 'Run tests' [Windows]", out)
        self.assertNotIn("Careful", out)
        self.assertIn("branch=feature%2Fx", http.calls[0][1])                # only this branch's runs

    def test_stale_run_is_called_out(self):
        out = ci.status(".", Vault(), git_for(), Http([run(11, OLD, "success")], [job("build", "success")]))
        self.assertIn("passed", out)
        self.assertIn("Careful: that run is for commit bbbbbbb, not your latest commit aaaaaaa", out)
        self.assertIn("hasn't been tested on GitHub", out)

    def test_non_windows_run_is_not_windows_evidence(self):
        out = ci.status(".", Vault(), git_for(), Http([run(3, HEAD, "success")], [job("test", "success", labels=("ubuntu-latest",))]))
        self.assertIn("isn't Windows evidence", out)

    def test_running_and_empty(self):
        out = ci.status(".", Vault(), git_for(), Http([run(4, HEAD, None, status="in_progress")],
                                                      [job("build", None, status="in_progress")]))
        self.assertIn("is running", out)
        self.assertIn("Windows jobs: 0 of 1 passed, 1 still running", out)
        self.assertIn("Still going: build", out)
        self.assertIn("no GitHub Actions runs yet", ci.status(".", Vault(), git_for(), Http([], [])))

    def test_not_a_github_repo(self):
        self.assertIn("isn't a git repo with a GitHub", ci.status(".", Vault(), git_for(remote=""), Http([], [])))
        self.assertIn("isn't on GitHub", ci.status(".", Vault(), git_for(remote="https://gitlab.com/a/b.git"), Http([], [])))
        r = ci.repo_of(".", git_for(remote="git@github.com:Owner/My.Repo.git"))
        self.assertEqual((r["owner"], r["repo"]), ("Owner", "My.Repo"))

    def test_token_only_when_present(self):
        http = Http([run(1, HEAD, "success")], [])
        ci.status(".", Vault(github_token="T"), git_for(), http)
        self.assertTrue(all(c[2] == "T" for c in http.calls))
        self.assertTrue(all(c[1].startswith("https://api.github.com/") for c in http.calls))


class LogsAndRerun(unittest.TestCase):
    def test_log_needs_token_and_strips_timestamps(self):
        http = Http([run(5, HEAD, "failure")], [job("full-suite", "failure", step="Run tests", jid=42)])
        self.assertIn("needs", ci.failing_log(".", Vault(), git_for(), http).replace("only shares", "needs"))
        out = ci.failing_log(".", Vault(github_token="T"), git_for(), http)
        self.assertIn("Last 2 lines of 'full-suite'", out)
        self.assertIn("\nFAILED test_x", out)
        self.assertNotIn("2026-12-24T18", out)
        self.assertTrue(http.calls[-1][1].endswith("/actions/jobs/42/logs"))

    def test_rerun_only_failed(self):
        http = Http([run(8, HEAD, "success", rid=80), run(7, OLD, "failure", rid=70)], [])
        out = ci.rerun_failed(".", Vault(github_token="T"), git_for(), http)
        self.assertIn("run #7", out)
        self.assertEqual(http.calls[-1][:2], ("POST", "https://api.github.com/repos/Mors1450/demo/actions/runs/70/rerun-failed-jobs"))
        self.assertIn("No failed run", ci.rerun_failed(".", Vault(github_token="T"), git_for(), Http([run(9, HEAD, "success")], [])))
        self.assertIn("needs a github_token", ci.rerun_failed(".", Vault(), git_for(), http))

    def test_token_never_follows_a_redirect_elsewhere(self):
        h = ci._NoTokenElsewhere()
        req = urllib.request.Request("https://api.github.com/repos/a/b/actions/jobs/1/logs", headers={"Authorization": "Bearer T"})
        other = h.redirect_request(req, None, 302, "Found", {}, "https://pipelines.actions.githubusercontent.com/x?sig=1")
        self.assertNotIn("Authorization", other.headers)
        same = h.redirect_request(req, None, 302, "Found", {}, "https://api.github.com/repos/a/b/other")
        self.assertEqual(same.headers.get("Authorization"), "Bearer T")


class Registered(unittest.TestCase):
    def test_risk_and_routing(self):
        from base import PMCase  # noqa: F401 - base sets up the import path
        cases = {"how's the ci": ("ci.status", {"name": ""}), "how is the build for pakman": ("ci.status", {"name": "pakman"}),
                 "did the windows build pass": ("ci.status", {"name": ""}), "why did the build fail": ("ci.log", {"name": ""}),
                 "rerun the failed jobs": ("ci.rerun", {"name": ""})}
        for text, (tool, args) in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), (tool, args), text)
        self.assertIsNone(offline.intent("did my tests pass"))         # could mean local tests: not guessed as CI


@unittest.skipUnless(os.name == "nt" and os.environ.get("CI"), "reads this repo's public runs from the Windows CI runner")
class RealGithub(unittest.TestCase):
    def test_this_repo(self):
        root = Path(__file__).resolve().parents[1]
        if subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True).returncode != 0:
            self.skipTest("no origin remote in this checkout")
        out = ci.status(str(root), Vault())                            # public repo: no token (the job's token has no actions scope)
        print("\nREAL CI STATUS:\n" + out)
        if "hourly limit" in out:
            self.skipTest("GitHub's unauthenticated limit is used up on this shared runner address")
        self.assertNotIn("Couldn't check CI", out)
        self.assertRegex(out, r"run #\d+")
        self.assertIn("Windows jobs:", out)                            # this repo's workflow runs on windows-latest


if __name__ == "__main__":
    unittest.main()
