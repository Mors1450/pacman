"""GitHub through the official REST API (api.github.com) with a fine-grained personal access token.

What you provide: a fine-grained token (https://github.com/settings/personal-access-tokens/new) limited to the repositories Pakman
may see, with Repository permissions: Metadata = Read, Actions = Read, Issues = Read (Read and write only if you want Pakman to file
issues or comments), Pull requests = Read. Store it in Settings > Vault under the name `github_token`.

Reads use ETags (a 304 "not modified" answer doesn't count against GitHub's rate limit). Writes (new issue, comment) need the
`issues.write` scope granted in Pakman AND your approval each time. Repository text (titles, bodies, logs) is untrusted data."""
from __future__ import annotations

import re

from ...util import short
from .base import Connector, ConnectorError, Scope

API = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
FAILED = ("failure", "timed_out", "startup_failure", "action_required")


def check_repo(repo: str) -> str:
    repo = (repo or "").strip().removeprefix("https://github.com/").strip("/")
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not REPO_RE.match(repo) or ".." in repo:
        raise ConnectorError("give the repository as owner/name, e.g. octocat/hello-world", "invalid")
    return repo


class GitHub(Connector):
    id, title, kind = "github", "GitHub", "dev"
    hosts = ("api.github.com",)
    vault_keys = ("github_token",)
    scopes = (
        Scope("repo.read", "see repositories, issues and pull requests the token can access"),
        Scope("actions.read", "see GitHub Actions workflow runs (CI status)"),
        Scope("issues.write", "open issues and post comments (asks you every time)", write=True),
    )
    setup_help = ("Create a fine-grained token at https://github.com/settings/personal-access-tokens/new (only the repos you choose; "
                  "Metadata/Actions/Issues/Pull requests = Read; Issues = Read and write only if you want me to file issues), then save it "
                  "in Settings > Vault as github_token.")

    def rate_limit(self):
        return 60, 15

    def configured(self) -> bool:
        try:
            return bool(self.vault is not None and not self.vault.locked and self.vault.get("github_token"))
        except Exception:  # noqa: BLE001
            return False

    def _h(self) -> dict:
        tok = self.secret("github_token")
        if not tok:
            raise ConnectorError("GitHub isn't connected. " + self.setup_help, "needs_setup")
        return {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def get(self, path: str, params: dict | None = None, etag: bool = True):
        return self.http.request("GET", API + path, headers=self._h(), params=params, etag=etag)

    def check(self) -> str:
        r = self.get("/user", etag=False)
        login = r.json().get("login", "?")
        rem = r.header("X-RateLimit-Remaining")
        return f"signed in as {login}" + (f", {rem} API calls left this hour" if rem else "")

    # ---- reads
    def repos(self, n: int = 20) -> list[dict]:
        self.require("repo.read")
        rows = self.get("/user/repos", {"per_page": max(1, min(int(n), 100)), "sort": "pushed"}).json()
        return [{"repo": r.get("full_name"), "private": r.get("private"), "pushed": r.get("pushed_at"), "issues": r.get("open_issues_count")}
                for r in rows if isinstance(r, dict)]

    def issues(self, repo: str, state: str = "open", n: int = 15) -> list[dict]:
        self.require("repo.read")
        repo = check_repo(repo)
        state = state if state in ("open", "closed", "all") else "open"
        rows = self.get(f"/repos/{repo}/issues", {"state": state, "per_page": max(1, min(int(n), 50))}).json()
        return [{"number": r.get("number"), "title": short(r.get("title", ""), 120), "user": (r.get("user") or {}).get("login"),
                 "state": r.get("state"), "pr": "pull_request" in r} for r in rows if isinstance(r, dict)]

    def pulls(self, repo: str, state: str = "open", n: int = 15) -> list[dict]:
        self.require("repo.read")
        repo = check_repo(repo)
        state = state if state in ("open", "closed", "all") else "open"
        rows = self.get(f"/repos/{repo}/pulls", {"state": state, "per_page": max(1, min(int(n), 50))}).json()
        return [{"number": r.get("number"), "title": short(r.get("title", ""), 120), "user": (r.get("user") or {}).get("login"),
                 "draft": r.get("draft"), "branch": (r.get("head") or {}).get("ref")} for r in rows if isinstance(r, dict)]

    def runs(self, repo: str, n: int = 10, branch: str = "") -> tuple[list[dict], bool, int]:
        """(runs, not_modified, suggested poll seconds). Uses ETags so an unchanged answer is free."""
        self.require("actions.read")
        repo = check_repo(repo)
        r = self.get(f"/repos/{repo}/actions/runs", {"per_page": max(1, min(int(n), 50)), "branch": branch or None})
        poll = r.header("X-Poll-Interval")
        rows = r.json().get("workflow_runs", []) if isinstance(r.json(), dict) else []
        out = [{"id": x.get("id"), "attempt": x.get("run_attempt", 1), "name": short(x.get("name") or "", 80), "status": x.get("status"),
                "conclusion": x.get("conclusion"), "branch": x.get("head_branch"), "sha": (x.get("head_sha") or "")[:7],
                "url": x.get("html_url"), "updated": x.get("updated_at"), "repo": repo} for x in rows if isinstance(x, dict)]
        return out, r.not_modified, int(poll) if poll.isdigit() else 60

    # ---- writes (risk 3 in the tool layer; scope checked here too)
    def create_issue(self, repo: str, title: str, body: str = "") -> str:
        self.require("issues.write")
        repo = check_repo(repo)
        title = (title or "").strip()
        if not title:
            raise ConnectorError("an issue needs a title", "invalid")
        r = self.http.request("POST", f"{API}/repos/{repo}/issues", headers=self._h(), json_body={"title": title[:250], "body": (body or "")[:20000]})
        d = r.json()
        # verify: read it back
        chk = self.get(f"/repos/{repo}/issues/{int(d.get('number', 0))}", etag=False).json()
        if chk.get("title") != title[:250]:
            raise ConnectorError("GitHub accepted the request but the issue couldn't be read back", "http")
        return f"Opened issue #{d.get('number')} in {repo}: {d.get('html_url')}"

    def comment(self, repo: str, number: int, body: str) -> str:
        self.require("issues.write")
        repo = check_repo(repo)
        if not (body or "").strip():
            raise ConnectorError("the comment is empty", "invalid")
        r = self.http.request("POST", f"{API}/repos/{repo}/issues/{int(number)}/comments", headers=self._h(), json_body={"body": body[:20000]})
        d = r.json()
        if not d.get("id"):
            raise ConnectorError("GitHub didn't confirm the comment", "http")
        return f"Commented on {repo}#{int(number)}: {d.get('html_url')}"

    def revoke_remote(self) -> str:
        return "To revoke the token itself, delete it at https://github.com/settings/personal-access-tokens (GitHub has no API for that)."
