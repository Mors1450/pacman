"""Project scanner: languages, size, manifests, entry points, tests, git state and quick red flags."""
from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

LANGS = {".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".jsx": "JavaScript",
         ".go": "Go", ".rs": "Rust", ".c": "C", ".h": "C/C++", ".cpp": "C++", ".java": "Java", ".rb": "Ruby",
         ".php": "PHP", ".sh": "Shell", ".bash": "Shell", ".lua": "Lua", ".cs": "C#", ".kt": "Kotlin",
         ".swift": "Swift", ".html": "HTML", ".css": "CSS", ".sql": "SQL", ".md": "Markdown"}
MANIFESTS = ["requirements.txt", "pyproject.toml", "setup.py", "Pipfile", "package.json", "Cargo.toml", "go.mod",
             "pom.xml", "build.gradle", "Makefile", "CMakeLists.txt", "Dockerfile", "docker-compose.yml", "composer.json"]
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", "build", "dist", "target", ".tox", ".idea", ".cache"}
SECRET_RX = re.compile(r"(AKIA[0-9A-Z]{16}|sk-ant-[A-Za-z0-9_\-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,})")


def scan(path: str) -> str:
    root = Path(os.path.expanduser(path)).resolve()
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
    if (root / ".git").exists():
        try:
            r = subprocess.run(["git", "status", "--short", "--branch"], cwd=root, capture_output=True, text=True, timeout=10)
            lines = r.stdout.strip().splitlines()
            out.append(f"Git: {lines[0] if lines else 'repo'} - {max(0, len(lines) - 1)} changed file(s)")
        except (OSError, subprocess.TimeoutExpired):
            out.append("Git: repo")
    else:
        out.append("Git: not a repository")
    if todos:
        out.append(f"TODO/FIXME markers: {todos}")
    if big:
        out.append("Large files: " + ", ".join(big[:4]))
    if secrets:
        out.append("⚠ Possible secrets committed in: " + ", ".join(secrets))
    return "\n".join(out)
