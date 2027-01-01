"""Git integration with a risk classifier: reading is free, local changes are low-risk, anything that
rewrites history or talks to a remote asks first."""
from __future__ import annotations

import os
import shlex
import subprocess

from ..compat import child_flags
from ..computer.terminal import clean_env
from ..util import truncate
from ..paths import expand as _expand

READ = {"status", "diff", "log", "show", "branch", "rev-parse", "blame", "ls-files", "describe", "remote", "tag",
        "shortlog", "reflog", "grep", "ls-tree", "cat-file", "diff-tree", "stash"}
LOCAL = {"add", "commit", "switch", "checkout", "restore", "init", "fetch", "merge", "cherry-pick", "mv", "rm", "apply"}
REMOTE = {"push", "pull", "clone"}
DANGEROUS = {"reset", "clean", "rebase", "gc", "filter-branch", "update-ref", "worktree"}


def risk(args: str) -> tuple[int, str]:
    try:
        toks = shlex.split(args)
    except ValueError:
        return 3, "unparseable git arguments"
    if any(t in ("-c", "--exec-path", "--upload-pack", "--receive-pack", "--config") or t.startswith("--config") for t in toks):
        return 3, "git option that can run arbitrary programs"
    sub = next((t for t in toks if not t.startswith("-")), "")
    flags = " ".join(toks)
    if sub in READ:
        if sub == "stash" and any(t in toks for t in ("drop", "clear", "pop")):
            return 2, "git stash modifies your stash"
        if sub in ("branch", "tag", "remote") and any(t in toks for t in ("-d", "-D", "-m", "-M", "add", "remove", "rm", "set-url", "--delete")):
            return 2, f"git {sub} changes refs/remotes"
        return 0, "read-only git"
    if sub in REMOTE:
        return (2, "git pull/clone") if sub != "push" else (3, "git push sends your commits to a remote")
    if sub in DANGEROUS or "--force" in flags or " -f" in " " + flags or "--hard" in flags:
        return 3, f"git {sub} can destroy work or rewrite history"
    if sub == "checkout" and ("--" in toks or "." in toks):
        return 3, "git checkout discards local changes"
    if sub == "restore" and "." in toks:
        return 3, "git restore . discards local changes"
    if sub in LOCAL:
        return (1 if sub in ("add", "init", "fetch") else 2), f"git {sub} (local change)"
    return 3, f"unrecognised git command '{sub}'"


PROTECTED = ("main", "master", "release", "release/*", "production", "prod")
WRITES_BRANCH = {"commit", "merge", "cherry-pick", "rebase", "reset", "push", "revert", "am", "apply"}


def current_branch(path: str = ".") -> str:
    """The checked-out branch ('' when unknown / not a repo). Read-only and quick."""
    try:
        r = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=_expand(path or "."), capture_output=True,
                           text=True, timeout=5, stdin=subprocess.DEVNULL, env=clean_env({"GIT_TERMINAL_PROMPT": "0"}),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def branch_risk(args: str, path: str = ".", protected=PROTECTED, branch: str | None = None) -> tuple[int, str]:
    """Blueprint 219: commits and other history writes on a protected branch (main/master/release...) always ask, naming the
    branch; elsewhere the normal classifier decides. A push that names a protected branch asks too."""
    import fnmatch
    level, why = risk(args)
    try:
        toks = shlex.split(args)
    except ValueError:
        return level, why
    sub = next((t for t in toks if not t.startswith("-")), "")
    if sub not in WRITES_BRANCH:
        return level, why
    on = current_branch(path) if branch is None else branch
    named = [t.split(":")[-1] for t in toks[toks.index(sub) + 1:] if not t.startswith("-")] if sub == "push" else []
    hit = next((b for b in [on, *named] if b and any(fnmatch.fnmatch(b, p) for p in protected)), "")
    if hit:
        return max(level, 3), f"git {sub} on the protected branch '{hit}' - work on a feature branch instead, or confirm"
    return level, why


def run(tracker, args: str, path: str = ".", timeout: float = 60) -> tuple[bool, str]:
    cwd = _expand(path)
    env = clean_env({"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "GIT_PAGER": "cat", "PAGER": "cat"})
    proc = subprocess.Popen(["git"] + shlex.split(args), cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace", env=env, **child_flags())
    tracker.track(proc)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        return False, "git timed out"
    finally:
        tracker.untrack(proc)
    return proc.returncode == 0, truncate(out.strip() or "(no output)", 5000)
