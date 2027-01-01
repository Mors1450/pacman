"""Build one of YOUR projects (and its installer) and verify the build really produced something (blueprint 212).

Detects the build the project already defines (nothing is invented): `build.ps1` / `windows/build.ps1`, package.json
"build" script, pyproject.toml (python -m build), .sln/.csproj (dotnet build), Cargo.toml (cargo build --release), and an
Inno Setup script (.iss) for the installer. The build runs in Pakman's sandbox (network off, project folder writable,
time limit) and is risk 3: it runs the project's own code, so Guardian asks every time.
Verification: a zero exit code alone is not success. The report lists the artifacts that are new or changed since the build
started (dist/, build/, bin/Release, target/release, Output/, ...). No new artifact = "not verified".
The last verified build is remembered per project (commit + whether the tree was dirty), so "do I need to rebuild?" can be
answered from git: changes to code, build or installer files since then mean yes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from ..paths import expand as _expand

ART_DIRS = ("dist", "build", "out", "Output", "bin/Release", "target/release", "release", "installer/Output", "windows/Output")
ART_EXT = {".exe", ".msi", ".msix", ".whl", ".gz", ".zip", ".dll", ".js", ".html", ".nupkg", ".appx", ".7z"}


def _iscc() -> str:
    hit = shutil.which("ISCC") or shutil.which("iscc")
    if hit:
        return hit
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", "")):
        for ver in ("Inno Setup 6", "Inno Setup 5"):
            cand = Path(base or "") / ver / "ISCC.exe"
            if base and cand.is_file():
                return str(cand)
    return ""


def detect(root: Path, which=shutil.which) -> list[dict]:
    """Builds this project defines, app builds first, installer last: [{'kind', 'argv', 'installer'}]."""
    found = []
    for rel in ("build.ps1", "windows/build.ps1", "scripts/build.ps1"):
        if (root / rel).is_file():
            found.append({"kind": f"PowerShell {rel}", "installer": False,
                          "argv": ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(root / rel)]})
            break
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            if "build" in (json.loads(pkg.read_text(encoding="utf-8")).get("scripts") or {}) and which("npm"):
                found.append({"kind": "npm run build", "argv": ["npm", "run", "build", "--silent"], "installer": False})
        except (OSError, ValueError):
            pass
    if (root / "pyproject.toml").is_file():
        try:
            import build  # noqa: F401 - the PyPA 'build' package
            from ..compat import python_cmd
            found.append({"kind": "python -m build", "argv": [python_cmd(), "-m", "build", "--no-isolation"], "installer": False})
        except ImportError:
            pass
    sln = sorted(root.glob("*.sln")) or sorted(root.glob("*.csproj"))
    if sln and which("dotnet"):
        found.append({"kind": f"dotnet build {sln[0].name}", "argv": ["dotnet", "build", str(sln[0]), "-c", "Release", "--nologo"],
                      "installer": False})
    if (root / "Cargo.toml").is_file() and which("cargo"):
        found.append({"kind": "cargo build --release", "argv": ["cargo", "build", "--release", "--quiet"], "installer": False})
    iss = sorted(root.glob("*.iss")) + sorted(root.glob("windows/*.iss")) + sorted(root.glob("installer/*.iss"))
    if iss:
        exe = _iscc()
        found.append({"kind": f"Inno Setup {iss[0].relative_to(root).as_posix()}", "installer": True,
                      "argv": [exe, "/Q", str(iss[0])] if exe else [], "missing": "" if exe else "Inno Setup (ISCC.exe)"})
    return found


def artifacts(root: Path, since: float) -> list[tuple[str, int]]:
    out = []
    for d in ART_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for f in base.rglob("*"):
            try:
                if f.is_file() and f.suffix.lower() in ART_EXT and f.stat().st_mtime >= since - 1:
                    out.append((f.relative_to(root).as_posix(), f.stat().st_size))
            except OSError:
                continue
            if len(out) >= 200:
                break
    return sorted(out, key=lambda x: -x[1])


def _git(root: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


class BuildLog:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS project_builds(path TEXT PRIMARY KEY, commit_id TEXT, dirty INTEGER, kind TEXT, "
                  "at REAL, artifacts TEXT)")

    def record(self, root: Path, kind: str, arts: list, commit: str, dirty: bool, now: float | None = None) -> None:
        self.db.run("INSERT OR REPLACE INTO project_builds(path,commit_id,dirty,kind,at,artifacts) VALUES(?,?,?,?,?,?)",
                    (str(root), commit, int(dirty), kind, now or time.time(), json.dumps(arts[:20])))

    def last(self, root: Path) -> dict | None:
        return self.db.one("SELECT * FROM project_builds WHERE path=?", (str(root),))


RELEVANT = (".py", ".js", ".ts", ".tsx", ".jsx", ".cs", ".rs", ".go", ".c", ".cpp", ".h", ".html", ".css", ".iss", ".ps1",
            ".json", ".toml", ".spec", ".csproj", ".sln", ".xaml", ".ico", ".png", ".svg")


def needs_build(root: Path, log: BuildLog, git=_git) -> tuple[bool, str]:
    last = log.last(root)
    if not last:
        return True, "it has never been built and verified here"
    head = git(root, "rev-parse", "HEAD")
    if not head:
        return True, "it isn't a git repo, so I can't tell what changed since the last build"
    changed = set()
    if last["commit_id"] and last["commit_id"] != head:
        changed |= set(filter(None, git(root, "diff", "--name-only", last["commit_id"], head).splitlines()))
    changed |= set(filter(None, git(root, "diff", "--name-only", "HEAD").splitlines()))
    rel = sorted(f for f in changed if f.lower().endswith(RELEVANT) and not f.lower().startswith(("docs/", "tests/")))
    if rel:
        return True, f"{len(rel)} relevant file(s) changed since the last verified build, e.g. {', '.join(rel[:4])}"
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last["at"]))
    return False, f"nothing relevant changed since the last verified build ({last['kind']}, {when})"


def run(sandbox, path: str, log: BuildLog | None = None, installer: bool = False, timeout: float = 300,
        which=shutil.which, git=_git) -> str:
    root = Path(_expand(path)).resolve()
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    builds = detect(root, which)
    if not builds:
        return (f"I didn't find a build in {root.name}: no build.ps1, package.json 'build' script, pyproject.toml (with the "
                "'build' package), .sln/.csproj, Cargo.toml or Inno Setup .iss. Tell me the build command and I'll run it.")
    steps = [b for b in builds if not b["installer"]][:1] + ([b for b in builds if b["installer"]][:1] if installer else [])
    if installer and not any(b["installer"] for b in builds):
        return f"{root.name} has no Inno Setup (.iss) script, so there's no installer to build."
    lines, ok_all, all_arts = [], True, []
    for b in steps:
        if not b["argv"]:
            lines.append(f"{b['kind']}: skipped, {b.get('missing') or 'a tool'} isn't installed.")
            ok_all = False
            continue
        start = time.time()
        res = sandbox.run(b["argv"], timeout=timeout, network=False, cwd=root, rw=[str(root)], mem_mb=None,
                          env={"PYTHONDONTWRITEBYTECODE": "1"})
        arts = artifacts(root, start)
        out = (res.stdout + "\n" + res.stderr).strip()
        if res.timed_out:
            lines.append(f"{b['kind']}: TIMED OUT after {int(timeout)} s.")
            ok_all = False
        elif not res.ok:
            lines.append(f"{b['kind']}: FAILED (exit {res.rc}).\n" + out[-1500:])
            ok_all = False
        elif not arts:
            lines.append(f"{b['kind']}: finished without errors, but no new build output appeared in "
                         f"{', '.join(d for d in ART_DIRS[:6])}..., so the build is NOT verified.")
            ok_all = False
        else:
            lines.append(f"{b['kind']}: built and verified - {len(arts)} new or updated file(s):")
            lines += [f"  - {name} ({size / 1024:,.0f} KB)" for name, size in arts[:8]]
            all_arts += arts
        if not ok_all:
            break
    if ok_all and all_arts and log is not None:
        head = git(root, "rev-parse", "HEAD")
        log.record(root, " + ".join(b["kind"] for b in steps), all_arts, head, bool(git(root, "status", "--porcelain")))
    lines.append(f"[sandbox: {getattr(res, 'mode', '?')}, network off]" if steps and steps[0]["argv"] else "")
    return f"{root.name}:\n" + "\n".join(x for x in lines if x)
