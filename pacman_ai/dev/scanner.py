"""Project scanner: languages, size, manifests, entry points, tests, git state and quick red flags."""
from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from ..paths import expand as _expand

LANGS = {".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".jsx": "JavaScript",
         ".go": "Go", ".rs": "Rust", ".c": "C", ".h": "C/C++", ".cpp": "C++", ".java": "Java", ".rb": "Ruby",
         ".php": "PHP", ".sh": "Shell", ".bash": "Shell", ".lua": "Lua", ".cs": "C#", ".kt": "Kotlin",
         ".swift": "Swift", ".html": "HTML", ".css": "CSS", ".sql": "SQL", ".md": "Markdown"}
MANIFESTS = ["requirements.txt", "pyproject.toml", "setup.py", "Pipfile", "package.json", "Cargo.toml", "go.mod",
             "pom.xml", "build.gradle", "Makefile", "CMakeLists.txt", "Dockerfile", "docker-compose.yml", "composer.json"]
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", "build", "dist", "target", ".tox", ".idea", ".cache"}
SECRET_RX = re.compile(r"(AKIA[0-9A-Z]{16}|sk-ant-[A-Za-z0-9_\-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,})")


def facts(path: str, max_files: int = 50_000) -> dict:
    """What scan() reports, as data (used by project.review). Reads only."""
    root = Path(_expand(path)).resolve()
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    langs: Counter = Counter()
    loc: Counter = Counter()
    manifests, entry, tests, big, secrets, todos = [], [], [], [], [], 0
    nfiles = 0
    for dp, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP]
        rel_dir = Path(dp).relative_to(root)
        if rel_dir.name in ("tests", "test", "spec", "__tests__"):
            tests.append(str(rel_dir))
        if nfiles >= max_files:
            break
        for n in names:
            fp = Path(dp) / n
            nfiles += 1
            if n in MANIFESTS:
                manifests.append(str(fp.relative_to(root)))
            if n in ("main.py", "__main__.py", "app.py", "manage.py", "index.js", "main.go", "main.rs", "server.js", "cli.py"):
                entry.append(str(fp.relative_to(root)))
            lang = LANGS.get(fp.suffix.lower())
            try:
                size = fp.stat().st_size
            except OSError:
                continue
            if size > 5_000_000:
                big.append(f"{fp.relative_to(root)} ({size // 1_000_000}MB)")
            if lang and size < 1_500_000:
                try:
                    text = fp.read_text(errors="ignore", encoding="utf-8")
                except OSError:
                    continue
                langs[lang] += 1
                loc[lang] += text.count("\n") + 1
                todos += len(re.findall(r"\b(TODO|FIXME|HACK|XXX)\b", text))
                if lang != "Markdown" and SECRET_RX.search(text) and len(secrets) < 5:
                    secrets.append(str(fp.relative_to(root)))
            if n in (".env", "id_rsa", "id_ed25519") and len(secrets) < 5:
                secrets.append(str(fp.relative_to(root)) + " (secret-bearing file)")
    git = None
    if (root / ".git").exists():
        try:
            r = subprocess.run(["git", "status", "--short", "--branch"], cwd=root, capture_output=True, text=True, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            lines = r.stdout.strip().splitlines()
            git = {"branch": lines[0] if lines else "repo", "changed": max(0, len(lines) - 1)}
        except (OSError, subprocess.TimeoutExpired):
            git = {"branch": "repo", "changed": None}               # git isn't installed / didn't answer: unknown, not "clean"
    return {"root": root, "files": nfiles, "langs": langs, "loc": loc, "manifests": manifests, "entry": entry, "tests": tests,
            "big": big, "secrets": secrets, "todos": todos, "git": git, "partial": nfiles >= max_files}


def scan(path: str) -> str:
    f = facts(path, max_files=10 ** 9)
    root, nfiles, langs, loc, manifests, entry, tests = f["root"], f["files"], f["langs"], f["loc"], f["manifests"], f["entry"], f["tests"]
    big, secrets, todos = f["big"], f["secrets"], f["todos"]
    out = [f"Project: {root.name}  ({root})", f"Files: {nfiles}"]
    if langs:
        out.append("Languages: " + ", ".join(f"{l} {langs[l]} files/{loc[l]} lines" for l, _ in langs.most_common(6)))
    out.append("Manifests: " + (", ".join(manifests[:10]) or "none"))
    if "package.json" in manifests:
        try:
            pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
            out.append(f"  npm scripts: {', '.join(list(pkg.get('scripts', {}))[:8]) or 'none'}")
        except (OSError, ValueError):
            pass
    out.append("Entry points: " + (", ".join(entry[:6]) or "not obvious"))
    out.append("Tests: " + (", ".join(tests[:4]) if tests else "no test directory found"))
    if f["git"] is None:
        out.append("Git: not a repository")
    elif f["git"]["changed"] is None:
        out.append("Git: repo")
    else:
        out.append(f"Git: {f['git']['branch']} - {f['git']['changed']} changed file(s)")
    if todos:
        out.append(f"TODO/FIXME markers: {todos}")
    if big:
        out.append("Large files: " + ", ".join(big[:4]))
    if secrets:
        out.append("⚠ Possible secrets committed in: " + ", ".join(secrets))
    return "\n".join(out)


def attention(path: str) -> list[tuple[str, str]]:
    """[(level, what)] that needs attention in a project, most urgent first. level: high | medium | low."""
    f = facts(path)
    out = []
    if f["secrets"]:
        out.append(("high", "possible secrets in " + ", ".join(f["secrets"][:3])))
    g = f["git"]
    if g and g["changed"]:
        out.append(("medium", f"{g['changed']} uncommitted change(s)"))
    if g and re.search(r"\[ahead (\d+)", g["branch"] or ""):
        out.append(("medium", f"{re.search(r'ahead (\d+)', g['branch']).group(1)} commit(s) not pushed"))
    if g and re.search(r"behind (\d+)", g["branch"] or ""):
        out.append(("low", f"{re.search(r'behind (\d+)', g['branch']).group(1)} commit(s) behind the remote"))
    code = sum(v for k, v in f["langs"].items() if k != "Markdown")
    if code and not f["tests"]:
        out.append(("low", "no tests folder"))
    if f["todos"] >= 10:
        out.append(("low", f"{f['todos']} TODO/FIXME markers"))
    if f["big"]:
        out.append(("low", "large files: " + ", ".join(f["big"][:2])))
    if f["partial"]:
        out.append(("low", "very large project - only the first 50,000 files were checked"))
    return out
