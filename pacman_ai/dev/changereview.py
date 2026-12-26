"""Review uncommitted changes before a commit (blueprint 215): what changed, and a risk assessment from facts, not a model.

Read-only: only `git diff` / `git ls-files` run. The flags are rules with reasons, for example "secret-looking text was added",
"security code changed", "tests were deleted" or "code changed but no test did". They are prompts to look closer, not a
verdict that the change is correct.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .scanner import SECRET_RX

SENSITIVE = re.compile(r"(?:^|/)(?:security|guardian[^/]*|auth[^/]*|permissions?[^/]*|vault[^/]*|approvals?[^/]*|estop[^/]*)"
                       r"(?:/|\.py$)|^\.github/workflows/|(?:^|/)installer\.iss$|(?:^|/)build\.ps1$", re.I)
MANIFEST = re.compile(r"(?:^|/)(?:requirements[^/]*\.txt|pyproject\.toml|setup\.cfg|setup\.py|package(?:-lock)?\.json|"
                      r"Cargo\.toml|go\.mod|Pipfile(?:\.lock)?)$", re.I)
TESTFILE = re.compile(r"(?:^|/)(?:tests?/|test_[^/]*\.py$|[^/]*_test\.(?:py|go)$|[^/]*\.(?:test|spec)\.[jt]sx?$)", re.I)
CODE = re.compile(r"\.(?:py|js|ts|tsx|jsx|go|rs|cs|java|c|cpp|h|ps1)$", re.I)
BIG = 500


def _git(root: Path, *args: str, timeout: float = 20) -> str:
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, errors="replace", timeout=timeout,
                       stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                       env=dict(os.environ, GIT_PAGER="cat", PAGER="cat", GIT_TERMINAL_PROMPT="0"))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "git failed").strip()[:300])
    return r.stdout


def changes(root: Path) -> dict:
    """{files: [{path, added, removed, binary, new, deleted}], added_text: str}. Against HEAD; a repo with no commits yet
    compares against the empty tree."""
    root = Path(root)
    try:
        _git(root, "rev-parse", "--verify", "-q", "HEAD")
        base = "HEAD"
    except RuntimeError:
        base = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"     # git's empty tree: everything is new
    files: dict[str, dict] = {}
    for line in _git(root, "diff", "--numstat", base).splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            a, r, p = parts
            files[p] = {"path": p, "added": 0 if a == "-" else int(a), "removed": 0 if r == "-" else int(r),
                        "binary": a == "-", "new": False, "deleted": False}
    for line in _git(root, "diff", "--name-status", base).splitlines():
        st, _, p = line.partition("\t")
        if p in files:
            files[p]["new"], files[p]["deleted"] = st.startswith("A"), st.startswith("D")
    untracked = [p for p in _git(root, "ls-files", "--others", "--exclude-standard").splitlines() if p]
    added_text = []
    for p in untracked[:200]:
        fp = root / p
        try:
            text = fp.read_text(encoding="utf-8") if fp.stat().st_size < 300_000 else ""
        except (OSError, UnicodeDecodeError):
            files[p] = {"path": p, "added": 0, "removed": 0, "binary": True, "new": True, "deleted": False}
            continue
        files[p] = {"path": p, "added": text.count("\n") + (1 if text and not text.endswith("\n") else 0), "removed": 0,
                    "binary": False, "new": True, "deleted": False}
        added_text.append(text)
    diff = _git(root, "diff", "--unified=0", "--no-color", base)
    added_text += [ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    return {"files": sorted(files.values(), key=lambda f: f["path"]), "added_text": "\n".join(added_text)}


def assess(info: dict) -> tuple[str, list[tuple[str, str]]]:
    """(overall level, [(level, reason)]): level is high / medium / low."""
    files = info["files"]
    flags: list[tuple[str, str]] = []
    if SECRET_RX.search(info["added_text"] or ""):
        flags.append(("high", "secret-looking text (an API key or private key) is in the added lines - don't commit it"))
    secret_files = [f["path"] for f in files if Path(f["path"]).name.lower() in (".env", "id_rsa", "id_ed25519") and not f["deleted"]]
    if secret_files:
        flags.append(("high", "secret-bearing file added or changed: " + ", ".join(secret_files[:3])))
    sens = [f["path"] for f in files if SENSITIVE.search(f["path"])]
    if sens:
        flags.append(("high", "security, permission or build/installer code changed: " + ", ".join(sens[:4]) + " - review it line by line"))
    gone = [f["path"] for f in files if TESTFILE.search(f["path"]) and (f["deleted"] or (f["removed"] > f["added"] and f["removed"] >= 5))]
    if gone:
        flags.append(("medium", "tests deleted or shrunk: " + ", ".join(gone[:4])))
    code = [f for f in files if CODE.search(f["path"]) and not TESTFILE.search(f["path"])]
    if code and not any(TESTFILE.search(f["path"]) for f in files):
        flags.append(("medium", f"{len(code)} code file(s) changed but no test changed"))
    total = sum(f["added"] + f["removed"] for f in files)
    if total > BIG:
        flags.append(("medium", f"a large change ({total} lines) - harder to review; consider splitting it"))
    deps = [f["path"] for f in files if MANIFEST.search(f["path"])]
    if deps:
        flags.append(("low", "dependencies changed: " + ", ".join(deps[:4])))
    bins = [f["path"] for f in files if f["binary"]]
    if bins:
        flags.append(("low", "binary file(s): " + ", ".join(bins[:4])))
    level = "high" if any(lv == "high" for lv, _ in flags) else "medium" if any(lv == "medium" for lv, _ in flags) else "low"
    return level, flags


def review(root) -> str:
    root = Path(root)
    if not (root / ".git").exists():
        return f"{root.name} isn't a git repository, so there are no uncommitted changes to review."
    info = changes(root)
    files = info["files"]
    if not files:
        return f"{root.name}: no uncommitted changes."
    level, flags = assess(info)
    add, rem = sum(f["added"] for f in files), sum(f["removed"] for f in files)
    out = [f"{root.name}: {len(files)} file(s) changed, +{add} / -{rem} lines. Risk: {level.upper()}."]
    for f in files[:15]:
        tag = " (new)" if f["new"] else " (deleted)" if f["deleted"] else ""
        out.append(f"  {f['path']}{tag}  " + ("binary" if f["binary"] else f"+{f['added']} -{f['removed']}"))
    if len(files) > 15:
        out.append(f"  ... and {len(files) - 15} more")
    out += [f"[{lv}] {why}" for lv, why in flags] or ["No risk flags: small, no secrets, no security code, tests in step."]
    out.append("These are rule-based flags to look closer at, not proof the change is correct - the tests are the check.")
    return "\n".join(out)


def handoff(root, backlog=None, commits: int = 10) -> str:
    """Developer handoff notes (blueprint 225): where the project stands, from facts. Branch and how far it is from its upstream,
    recent commits, what is uncommitted and its risk, open backlog items, the test framework, and TODO count. Read-only."""
    from . import scanner, testrunner
    root = Path(root)
    out = [f"# Handoff: {root.name}", f"Folder: {root}"]
    if (root / ".git").exists():
        try:
            branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
        except RuntimeError:
            branch = "(no commits yet)"
        line = f"Branch: {branch}"
        try:
            ahead, behind = _git(root, "rev-list", "--left-right", "--count", "HEAD...@{upstream}").split()
            line += f" - {ahead} commit(s) not pushed, {behind} not pulled"
        except (RuntimeError, ValueError):
            line += " - no upstream branch"
        out.append(line)
        try:
            log = _git(root, "log", f"-{int(commits)}", "--pretty=format:%h %ad %s", "--date=short").strip()
        except RuntimeError:
            log = ""
        out.append("\n## Recent commits\n" + (log or "(none)"))
        out.append("\n## Uncommitted\n" + review(root))
    else:
        out.append("Not a git repository - no history to hand over.")
    if backlog is not None:
        items = backlog.items(str(root))
        out.append("\n## Backlog\n" + ("\n".join(f"#{i['id']} [{i['status']}] {i['title']}" for i in items) or "(nothing open)"))
    found = testrunner.detect(root)
    f = scanner.facts(str(root))
    out.append("\n## Checks\n" + (f"Tests: {found[0]} (run them before changing anything)" if found else "Tests: none detected")
               + f"\nTODO/FIXME markers: {f['todos']}")
    return "\n".join(out)


def _long_files(root: Path, limit: int = 600, cap: int = 2000) -> list[tuple[str, int]]:
    from .scanner import LANGS, SKIP
    out, seen = [], 0
    for p in root.rglob("*"):
        if any(x in p.parts for x in SKIP) or not p.is_file() or LANGS.get(p.suffix.lower()) in (None, "Markdown"):
            continue
        seen += 1
        if seen > cap:
            break
        try:
            n = p.read_text(encoding="utf-8", errors="ignore").count("\n") + 1
        except OSError:
            continue
        if n > limit:
            out.append((p.relative_to(root).as_posix(), n))
    return sorted(out, key=lambda x: -x[1])


def scorecard(root, test_result: tuple[bool | None, str] | None = None) -> str:
    """Blueprint 233: a rule-based quality scorecard. Each area gets good / fair / needs work, with the facts behind it. It
    gives no single number (that would claim a precision these rules don't have). `test_result` = (passed?, summary) when the
    tests were actually run; otherwise the card says they weren't."""
    from . import scanner, testrunner
    root = Path(root)
    f = scanner.facts(str(root))
    rows = []
    found = testrunner.detect(root)
    if test_result is not None and test_result[0] is not None:
        rows.append(("Tests", "good" if test_result[0] else "needs work", ("pass" if test_result[0] else "FAIL") + f" ({test_result[1]})"))
    elif found:
        rows.append(("Tests", "fair", f"{found[0]} tests exist but weren't run for this card (say 'run the tests of my project')"))
    else:
        rows.append(("Tests", "needs work", "no automated tests found"))
    long_ = _long_files(root)
    code_files = sum(n for lang, n in f["langs"].items() if lang != "Markdown")
    todo_rate = f["todos"] / max(1, code_files)
    m_level = "good" if not long_ and todo_rate < 1 else "fair" if len(long_) <= 3 and todo_rate < 3 else "needs work"
    rows.append(("Maintainability", m_level, f"{len(long_)} file(s) over 600 lines" + (f" (longest {long_[0][0]}, {long_[0][1]} lines)" if long_ else "")
                 + f"; {f['todos']} TODO/FIXME markers in {code_files} code file(s)"))
    sec = []
    if f["secrets"]:
        sec.append("possible secrets in " + ", ".join(f["secrets"][:3]))
    if (root / ".git").exists():
        try:
            lvl, flags = assess(changes(root))
            if lvl == "high":
                sec.append("uncommitted changes rate HIGH: " + flags[0][1][:80])
        except RuntimeError:
            pass
    rows.append(("Security", "needs work" if sec else "good", "; ".join(sec) or "no secret-looking text found; no high-risk uncommitted changes"))
    has_readme = any(p.name.lower().startswith("readme") for p in root.iterdir() if p.is_file())
    has_license = any(p.name.lower().startswith(("license", "licence", "copying")) for p in root.iterdir() if p.is_file())
    rows.append(("Docs", "good" if has_readme else "needs work", ("README present" if has_readme else "no README") + ("; licence present" if has_license else "; no licence file")))
    g = f["git"]
    if g is None:
        rows.append(("Version control", "needs work", "not a git repository - no history or undo"))
    else:
        ignore = (root / ".gitignore").is_file()
        changed = g["changed"]
        rows.append(("Version control", "good" if ignore and changed in (0, None) else "fair",
                     ("clean" if changed == 0 else f"{changed} uncommitted change(s)" if changed else "status unknown") + ("" if ignore else "; no .gitignore")))
    out = [f"Quality scorecard: {root.name}"] + [f"  {area:<16} {lvl.upper():<11} {why}" for area, lvl, why in rows]
    out.append("Rule-based facts, not a code review: they show where to look, not whether the code is right.")
    return "\n".join(out)
