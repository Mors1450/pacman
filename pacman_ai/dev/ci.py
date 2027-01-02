"""GitHub Actions status for your project, with the Windows jobs called out (blueprint 213, 212).

* `status(folder)`: finds the repo from `git remote get-url origin`, the checked-out branch and HEAD commit, then reads the
  latest workflow runs for that branch: which finished, which failed, the failing job and step, which jobs ran on Windows,
  and whether the newest run is actually for your latest commit (an old green run proves nothing about new code).
* `failing_log(folder)`: the last lines of the first failed job's log (GitHub needs a token for logs).
* `rerun_failed(folder)`: re-runs only the failed jobs of the newest failed run (risk 3: it starts work on GitHub).
A `github_token` in the Vault is optional for public repos (60 requests an hour without one) and needed for private ones,
logs and re-runs. Read-only by default; nothing is pushed, merged or released from here.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from ..paths import expand as _expand

API = "https://api.github.com"
_REMOTE = re.compile(r"github\.com[:/]+([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+?)(?:\.git)?/?$")


class CIError(Exception):
    pass


def _git(folder: str, *args: str) -> str:
    from pacman_ai.computer.terminal import clean_env
    try:
        r = subprocess.run(["git", *args], cwd=_expand(folder or "."), capture_output=True, text=True, timeout=10,
                           stdin=subprocess.DEVNULL, env=clean_env({"GIT_TERMINAL_PROMPT": "0"}),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def repo_of(folder: str, git=None) -> dict:
    g = git or _git
    url = g(folder, "remote", "get-url", "origin")
    m = _REMOTE.search(url or "")
    if not m:
        raise CIError("this folder isn't a git repo with a GitHub 'origin' remote" if url == "" else
                      f"the origin remote isn't on GitHub ({url[:80]})")
    return {"owner": m.group(1), "repo": m.group(2), "branch": g(folder, "rev-parse", "--abbrev-ref", "HEAD"),
            "head": g(folder, "rev-parse", "HEAD")}


class _NoTokenElsewhere(urllib.request.HTTPRedirectHandler):
    """Follow GitHub's redirects (logs live on its blob storage) but never carry the token to another host."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlparse(newurl).hostname != urllib.parse.urlparse(req.full_url).hostname:
            for k in list(new.headers):
                if k.lower() == "authorization":
                    del new.headers[k]
            new.unredirected_hdrs.pop("Authorization", None)
        return new


def _http(method: str, url: str, token: str = "", raw: bool = False, http=None):
    if http is not None:
        return http(method, url, token)
    from pacman_ai.computer.web import UA
    req = urllib.request.Request(url, method=method, headers={"User-Agent": UA, "Accept": "application/vnd.github+json",
                                                              "X-GitHub-Api-Version": "2022-11-28",
                                                              **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.build_opener(_NoTokenElsewhere).open(req, timeout=20) as r:   # logs redirect to GitHub's blob storage
            body = r.read(4_000_000)
            return body.decode("utf-8", "replace") if raw else (json.loads(body or b"{}") if body else {})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise CIError("GitHub says not found (a private repo needs a github_token in the Vault)") from None
        if e.code in (401, 403):
            limited = e.headers.get("X-RateLimit-Remaining") == "0"
            raise CIError("GitHub's hourly limit for requests without a token is used up; add a github_token to the Vault"
                          if limited else "GitHub refused the request (the token may lack 'actions' access)") from None
        raise CIError(f"GitHub returned HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CIError(f"couldn't reach GitHub: {e}") from None


def _runs(r: dict, token: str, http=None, n: int = 10) -> list[dict]:
    q = urllib.parse.urlencode({"branch": r["branch"], "per_page": n}) if r["branch"] and r["branch"] != "HEAD" else f"per_page={n}"
    data = _http("GET", f"{API}/repos/{r['owner']}/{r['repo']}/actions/runs?{q}", token, http=http)
    return [x for x in (data.get("workflow_runs") or []) if isinstance(x, dict)]


def _jobs(r: dict, run_id: int, token: str, http=None) -> list[dict]:
    data = _http("GET", f"{API}/repos/{r['owner']}/{r['repo']}/actions/runs/{int(run_id)}/jobs?per_page=50", token, http=http)
    return [x for x in (data.get("jobs") or []) if isinstance(x, dict)]


def _is_windows(job: dict) -> bool:
    labels = " ".join(map(str, job.get("labels") or [])).lower()
    return "windows" in labels or "windows" in str(job.get("runner_name") or "").lower()


def summary(folder: str, token: str = "", git=None, http=None) -> dict:
    r = repo_of(folder, git)
    runs = _runs(r, token, http)
    if not runs:
        return {"repo": r, "runs": [], "latest": None, "jobs": []}
    latest = runs[0]
    jobs = _jobs(r, latest["id"], token, http)
    return {"repo": r, "runs": runs, "latest": latest, "jobs": jobs}


def describe(s: dict) -> str:
    r = s["repo"]
    where = f"{r['owner']}/{r['repo']}" + (f" ({r['branch']})" if r["branch"] and r["branch"] != "HEAD" else "")
    if not s["latest"]:
        return f"{where}: no GitHub Actions runs yet for this branch."
    run = s["latest"]
    state = run.get("conclusion") or run.get("status") or "?"
    word = {"success": "passed", "failure": "FAILED", "cancelled": "was cancelled", "in_progress": "is running",
            "queued": "is queued", "timed_out": "timed out", "action_required": "is waiting for approval"}.get(state, state)
    lines = [f"{where}: '{run.get('name', 'workflow')}' run #{run.get('run_number', '?')} {word} ({(run.get('updated_at') or '')[:16].replace('T', ' ')} UTC)."]
    sha = str(run.get("head_sha") or "")
    if r["head"] and sha and sha != r["head"]:
        newer = next((x for x in s["runs"] if x.get("head_sha") == r["head"]), None)
        lines.append(f"Careful: that run is for commit {sha[:7]}, not your latest commit {r['head'][:7]}" +
                     (" (a run for it exists further down)." if newer else ". Your latest commit hasn't been tested on GitHub (not pushed yet?)."))
    win = [j for j in s["jobs"] if _is_windows(j)]
    if win:
        done = [j for j in win if j.get("conclusion")]
        ok = [j for j in done if j.get("conclusion") == "success"]
        lines.append(f"Windows jobs: {len(ok)} of {len(win)} passed" + (f", {len(win) - len(done)} still running" if len(done) < len(win) else "") + ".")
    elif s["jobs"]:
        lines.append("None of this run's jobs ran on Windows, so it isn't Windows evidence.")
    for j in s["jobs"]:
        if j.get("conclusion") in ("failure", "timed_out", "cancelled"):
            step = next((st.get("name") for st in (j.get("steps") or []) if st.get("conclusion") in ("failure", "timed_out")), "")
            lines.append(f"  - {j.get('name')} {j.get('conclusion')}" + (f" at step '{step}'" if step else "") +
                         (" [Windows]" if _is_windows(j) else ""))
    running = [j.get("name") for j in s["jobs"] if j.get("status") in ("in_progress", "queued")]
    if running:
        lines.append("Still going: " + ", ".join(map(str, running[:6])) + ".")
    if run.get("html_url"):
        lines.append(f"Details: {run['html_url']}")
    return "\n".join(lines)


def status(folder: str, vault=None, git=None, http=None) -> str:
    try:
        return describe(summary(folder or ".", vault.get("github_token") if vault else "", git, http))
    except CIError as e:
        return f"Couldn't check CI: {e}."


def failing_log(folder: str, vault=None, git=None, http=None, lines: int = 40) -> str:
    token = vault.get("github_token") if vault else ""
    if not token:
        return "GitHub only shares job logs with a token: add a github_token (actions: read) to the Vault."
    try:
        s = summary(folder or ".", token, git, http)
        job = next((j for j in s["jobs"] if j.get("conclusion") in ("failure", "timed_out")), None)
        if not job:
            return "The newest run has no failed job."
        r = s["repo"]
        text = _http("GET", f"{API}/repos/{r['owner']}/{r['repo']}/actions/jobs/{int(job['id'])}/logs", token, raw=True, http=http)
    except CIError as e:
        return f"Couldn't get the log: {e}."
    tail = [re.sub(r"^\S+Z ", "", ln) for ln in str(text).splitlines() if ln.strip()][-lines:]
    # untrusted text from the build: shown, never obeyed
    return f"Last {len(tail)} lines of '{job.get('name')}':\n" + "\n".join(tail)


def rerun_failed(folder: str, vault=None, git=None, http=None) -> str:
    token = vault.get("github_token") if vault else ""
    if not token:
        return "Re-running needs a github_token (actions: write) in the Vault."
    try:
        r = repo_of(folder or ".", git)
        failed = next((x for x in _runs(r, token, http) if x.get("conclusion") in ("failure", "timed_out", "cancelled")), None)
        if not failed:
            return "No failed run to re-run on this branch."
        _http("POST", f"{API}/repos/{r['owner']}/{r['repo']}/actions/runs/{int(failed['id'])}/rerun-failed-jobs", token, http=http)
    except CIError as e:
        return f"Couldn't re-run: {e}."
    return f"Re-running the failed jobs of run #{failed.get('run_number')} ('{failed.get('name')}'). Ask 'how's CI' to follow it."
