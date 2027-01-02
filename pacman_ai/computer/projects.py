"""Find and open the user's own projects by name ("open my website project in VS Code").

Where projects come from, in order:
  1. the Projects page (a project with a linked folder - the user said "this is my X project");
  2. folders directly inside the usual Windows code locations: Documents\\PakmanProjects (what Pakman built),
     %USERPROFILE%\\source\\repos (Visual Studio), Documents\\GitHub (GitHub Desktop), and ~\\Projects, ~\\Documents\\Projects, ~\\code, ~\\dev.
Nothing else is scanned: no indexing of the whole PC.

A name must match ONE project. Two candidates means we ask which one - we never guess a folder (blueprint: resolve ambiguous targets
before acting)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from ..paths import expand as _expand

ROOTS = ("Documents/PakmanProjects", "source/repos", "Documents/GitHub", "Projects", "Documents/Projects", "code", "dev")
FILLER = {"my", "the", "a", "project", "projects", "repo", "repository", "folder", "workspace", "code", "app", "site"}


def _words(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text))           # MyWebsite -> My Website
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def _key(text: str) -> list[str]:
    w = _words(text)
    return [x for x in w if x not in FILLER] or w


def candidates(db=None, home: Path | None = None) -> list[dict]:
    """[{name, path, source}] - existing folders only, Projects-page entries first, no duplicates."""
    home = Path(home) if home else Path.home()
    out: list[dict] = []
    seen: set[str] = set()

    def add(name: str, path: str, source: str):
        try:
            p = Path(_expand(path)).resolve()
        except OSError:
            return
        k = os.path.normcase(str(p))
        if k in seen or not p.is_dir():
            return
        seen.add(k)
        out.append({"name": str(name), "path": str(p), "source": source})

    if db is not None:
        try:
            rows = db.query("SELECT g.title AS title, f.path AS path FROM project_folders f JOIN goals g ON g.id = f.goal_id "
                            "WHERE COALESCE(g.status, '') != 'dropped'")
        except Exception:  # noqa: BLE001 - no Projects table yet (the page was never opened)
            rows = []
        for r in rows:
            add(r["title"], r["path"], "Projects page")
    for rel in ROOTS:
        root = home / rel
        try:
            kids = sorted(root.iterdir(), key=lambda p: p.name.lower()) if root.is_dir() else []
        except OSError:
            kids = []
        for kid in kids[:300]:
            if kid.name.startswith(".") or kid.is_symlink():
                continue
            add(kid.name, str(kid), str(root))
    return out


def find(name: str, db=None, home: Path | None = None) -> list[dict]:
    """Projects whose name contains every meaningful word of `name`; an exact name match beats partial ones."""
    want = _key(name)
    if not want:
        return []
    found = []
    for c in candidates(db, home):
        have = _key(c["name"])
        joined = "".join(have)
        if have == want or "".join(want) == joined:
            c = dict(c, exact=True)
        elif all(any(h.startswith(w) or w in joined for h in have) for w in want):
            c = dict(c, exact=False)
        else:
            continue
        found.append(c)
    exact = [c for c in found if c["exact"]]
    return exact or found


def describe(found: list[dict]) -> str:
    return "\n".join(f"  {c['name']} - {c['path']} ({c['source']})" for c in found[:10])


def locate(name: str, db=None, home: Path | None = None) -> dict:
    """The ONE project `name` means, or a clear error (none / which one?). An exact folder path of a known project also works
    (that is what the user's answer to 'which one?' carries, so two folders with the same name stay distinguishable)."""
    if re.match(r"^[A-Za-z]:[\\/]|^[\\/]", str(name or "")):
        try:
            key = os.path.normcase(str(Path(_expand(name)).resolve()))
        except OSError:
            key = ""
        same = [c for c in candidates(db, home) if os.path.normcase(c["path"]) == key]
        if same:
            return same[0]
    found = find(name, db, home)
    if not found:
        known = candidates(db, home)
        tip = ("Projects I know: " + ", ".join(c["name"] for c in known[:8]) + ".") if known else (
            "I don't know any projects yet. Add one on the Projects page with its folder, or keep it in Documents\\GitHub or source\\repos.")
        raise FileNotFoundError(f"I couldn't find a project called '{name}'. {tip}")
    if len(found) > 1:
        from ..core.actions import needs_choice
        raise needs_choice(LookupError, f"More than one project matches '{name}'. Which one?", "name",
                           [c["path"] for c in found[:10]], [f"{c['name']} - {c['path']}" for c in found[:10]])
    return found[0]


def open_project(name: str, app: str = "", db=None, home: Path | None = None, open_with=None, open_path=None) -> str:
    """Open the project's folder in `app` (an editor such as VS Code) or, with no app, in File Explorer."""
    p = locate(name, db, home)
    app = str(app or "").strip()
    if app and app.lower() not in ("explorer", "file explorer", "files", "windows explorer"):
        if open_with is None:
            from .desk import open_with
        open_with(p["path"], app)
        return f"Opened project {p['name']} ({p['path']}) in {app}."
    if open_path is None:
        from .desk import open_path
    open_path(p["path"])
    return f"Opened project {p['name']} ({p['path']}) in File Explorer."
