#!/usr/bin/env python3
"""Backup and rollback. `save "why"` snapshots the working tree (incl. uncommitted changes) as a git bundle + patch under .backups/ and
makes a git tag-free ref; `list` shows them; `restore <name>` brings the tree back (it saves the current state first, so a restore is undoable)."""
import datetime as dt
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / ".backups"


def git(*a, check=True):
    r = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(f"git {' '.join(a)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def save(why: str) -> str:
    DIR.mkdir(exist_ok=True)
    name = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + "".join(c if c.isalnum() else "-" for c in why)[:30].strip("-")
    head = git("rev-parse", "HEAD")
    patch = git("diff", "HEAD", "--binary", check=False)
    untracked = [u for u in git("ls-files", "--others", "--exclude-standard").splitlines() if u and not u.startswith(".backups/")]
    (DIR / f"{name}.json").write_text(__import__("json").dumps({"why": why, "head": head, "untracked": untracked}), encoding="utf-8")
    (DIR / f"{name}.patch").write_text(patch + "\n", encoding="utf-8")
    if untracked:
        subprocess.run(["tar", "-cf", str(DIR / f"{name}.untracked.tar"), *untracked], cwd=ROOT, check=False)
    git("update-ref", f"refs/backups/{name}", head)
    return name


def restore(name: str) -> None:
    meta = DIR / f"{name}.json"
    if not meta.exists():
        raise SystemExit(f"no backup called {name} (see: backup.py list)")
    undo = save("before-restore-" + name)
    m = __import__("json").loads(meta.read_text(encoding="utf-8"))
    git("checkout", "-f", m["head"], "--", ".")
    patch = DIR / f"{name}.patch"
    if patch.read_text(encoding="utf-8").strip():
        subprocess.run(["git", "apply", "--binary", str(patch)], cwd=ROOT, check=True)
    tar = DIR / f"{name}.untracked.tar"
    if tar.exists():
        subprocess.run(["tar", "-xf", str(tar)], cwd=ROOT, check=True)
    print(f"restored {name}; your previous state was saved as {undo} (restore it to undo)")


def main() -> None:
    a = sys.argv[1:]
    if a[:1] == ["save"]:
        print("saved", save(" ".join(a[1:]) or "manual"))
    elif a[:1] == ["list"]:
        for f in sorted(DIR.glob("*.json")) if DIR.exists() else []:
            print(f.stem, "-", __import__("json").loads(f.read_text(encoding="utf-8"))["why"])
    elif a[:1] == ["restore"] and len(a) > 1:
        restore(a[1])
    else:
        raise SystemExit("usage: backup.py save [why] | list | restore <name>")


if __name__ == "__main__":
    main()
