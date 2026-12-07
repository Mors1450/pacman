"""Safe updates: install a new Pakman zip, prove it works, and roll back by itself if it doesn't.

Steps (any failure before the swap leaves the running copy untouched; any failure after it restores the old copy):
  1. inspect the zip (no absolute paths, no '..', no links, size limits) and read its version
  2. copy the current code aside (a rollback point)
  3. unpack to a staging folder, byte-compile every file, and smoke-test it in a throw-away home
  4. swap the folders, smoke-test again from the real location
  5. record the update; keep the last few rollback points
Your data (~/.pacman) is never touched by an update."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from .. import __version__, paths

CODE_DIRS = ("pacman_ai", "plugins_builtin")
EXTRA_DIRS = ("tests", "extras")                 # not code Pakman runs, but they should match the version you're on
EXTRA_FILES = ("README.md", "install.sh")
ALL_DIRS = CODE_DIRS + EXTRA_DIRS
MAX_UNPACKED = 80 * 1024 * 1024
MAX_FILES = 3000
KEEP_POINTS = 5

SMOKE = r"""
import sys, os
import pacman_ai
from pacman_ai.app import PacMan
a = PacMan()
n = len(a.registry.names())
assert n >= 100, f"only {n} tools registered"
r = a.ask("what time is it")
assert r.answer, "no answer from the offline brain"
a.stop_services()
print("SMOKE_OK", pacman_ai.__version__, n)
"""


class UpdateError(Exception):
    pass


def vkey(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4]) or (0,)


def inspect_zip(zip_path: str | Path) -> dict:
    """Validate the archive and return {root, version, files, bytes}. Raises UpdateError with a plain-language reason."""
    p = Path(zip_path)
    if not p.is_file():
        raise UpdateError(f"{p} doesn't exist")
    try:
        zf = zipfile.ZipFile(p)
    except zipfile.BadZipFile as e:
        raise UpdateError("that isn't a valid zip file") from e
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise UpdateError("the zip has too many files to be a Pakman release")
        total = 0
        for i in infos:
            parts = Path(i.filename).parts
            if i.filename.startswith(("/", "\\")) or ".." in parts or (parts and re.match(r"^[A-Za-z]:", parts[0])):
                raise UpdateError(f"unsafe path in the zip: {i.filename}")
            if (i.external_attr >> 16) & 0o170000 == 0o120000:
                raise UpdateError(f"the zip contains a symbolic link ({i.filename}); refusing")
            total += i.file_size
        if total > MAX_UNPACKED:
            raise UpdateError("the zip unpacks to far more data than a Pakman release should")
        inits = [i.filename for i in infos if i.filename.endswith("pacman_ai/__init__.py")]
        if not inits:
            raise UpdateError("this zip doesn't contain Pakman (no pacman_ai/__init__.py)")
        init = min(inits, key=len)
        root = init[: -len("pacman_ai/__init__.py")]
        m = re.search(r'__version__\s*=\s*"([^"]+)"', zf.read(init).decode("utf-8", "replace"))
        if not m:
            raise UpdateError("can't read the version from this zip")
        return {"root": root, "version": m.group(1), "files": len(infos), "bytes": total}


def _smoke(code_root: Path, timeout: int = 180) -> tuple[bool, str]:
    """Import the code at code_root and run one offline request, in a throw-away home so real data is never touched."""
    with tempfile.TemporaryDirectory(prefix="pm-smoke-") as home:
        env = dict(os.environ, PACMAN_HOME=home, PYTHONDONTWRITEBYTECODE="1")
        env.pop("PACMAN_VAULT_PASSWORD", None)
        try:
            r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(code_root), SMOKE)],
                               capture_output=True, text=True, timeout=timeout, env=env, cwd=home)
        except subprocess.TimeoutExpired:
            return False, "the new version hung during its start-up test"
    if r.returncode == 0 and "SMOKE_OK" in r.stdout:
        return True, r.stdout.strip().splitlines()[-1]
    tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
    return False, " | ".join(tail)[:400] or "the start-up test failed"


def _compile_all(root: Path) -> None:
    """Syntax-check the code that will actually run (tests/extras are copied but never block an update)."""
    for f in (f for name in CODE_DIRS for f in (root / name).rglob("*.py")):
        try:
            compile(f.read_bytes(), str(f), "exec", dont_inherit=True)
        except SyntaxError as e:
            raise UpdateError(f"{f.relative_to(root)} has a syntax error on line {e.lineno}: {e.msg}") from e


class Updater:
    def __init__(self, target: Path | None = None, points_dir: Path | None = None, smoke=_smoke, on_done=None):
        self.target = Path(target) if target else paths.PROJECT_DIR
        self.points = Path(points_dir) if points_dir else paths.sub("backups", "updates")
        self.smoke, self.on_done = smoke, on_done

    # ---- rollback points
    def list_points(self) -> list[dict]:
        out = []
        for d in sorted((p for p in self.points.iterdir() if p.is_dir()), reverse=True):
            meta = {}
            try:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            out.append({"name": d.name, "version": meta.get("version", "?"), "time": meta.get("time", 0)})
        return out

    def _save_point(self) -> Path:
        d = self.points / time.strftime("%Y%m%d-%H%M%S")
        n = 1
        while d.exists():
            d = self.points / (time.strftime("%Y%m%d-%H%M%S") + f"-{n}")
            n += 1
        d.mkdir(parents=True)
        for name in ALL_DIRS:
            src = self.target / name
            if src.exists():
                shutil.copytree(src, d / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in EXTRA_FILES:
            if (self.target / name).is_file():
                shutil.copy2(self.target / name, d / name)
        ver = "?"
        try:
            ver = re.search(r'__version__\s*=\s*"([^"]+)"', (self.target / "pacman_ai/__init__.py").read_text(encoding="utf-8")).group(1)
        except (OSError, AttributeError):
            pass
        (d / "meta.json").write_text(json.dumps({"version": ver, "time": time.time()}), encoding="utf-8")
        for old in sorted((p for p in self.points.iterdir() if p.is_dir()))[:-KEEP_POINTS]:
            shutil.rmtree(old, ignore_errors=True)
        return d

    def _install_tree(self, src_root: Path, names: tuple = CODE_DIRS) -> None:
        """Swap folders with a rename dance so there's never a half-written pacman_ai."""
        olds = []
        try:
            for name in names:
                new = self.target / (name + ".__new")
                old = self.target / (name + ".__old")
                shutil.rmtree(new, ignore_errors=True)
                shutil.rmtree(old, ignore_errors=True)
                if (src_root / name).exists():
                    shutil.copytree(src_root / name, new, ignore=shutil.ignore_patterns("__pycache__"))
                    if (self.target / name).exists():
                        os.rename(self.target / name, old)
                        olds.append((name, old))
                    os.rename(new, self.target / name)
        except Exception:
            for name, old in olds:
                shutil.rmtree(self.target / name, ignore_errors=True)
                os.rename(old, self.target / name)
            raise
        for _, old in olds:
            shutil.rmtree(old, ignore_errors=True)

    def _install_extras(self, src_root: Path) -> None:
        """Docs, tests, extras and install.sh follow the code, so the README and test suite you have match the version you run.
        A problem here never blocks an update (the code is what matters)."""
        try:
            self._install_tree(src_root, EXTRA_DIRS)
            for name in EXTRA_FILES:
                if (src_root / name).is_file():
                    shutil.copy2(src_root / name, self.target / name)
            if (self.target / "install.sh").is_file():
                os.chmod(self.target / "install.sh", 0o755)
        except Exception:  # noqa: BLE001
            pass

    def _restore_point(self, d: Path) -> None:
        for name in ALL_DIRS:
            if (d / name).exists():
                shutil.rmtree(self.target / name, ignore_errors=True)
                shutil.copytree(d / name, self.target / name)
        for name in EXTRA_FILES:
            if (d / name).is_file():
                shutil.copy2(d / name, self.target / name)

    # ---- the update
    def check(self, zip_path: str | Path) -> dict:
        info = inspect_zip(zip_path)
        cur = self.current_version()
        info.update(current=cur, newer=vkey(info["version"]) > vkey(cur), same=vkey(info["version"]) == vkey(cur))
        return info

    def current_version(self) -> str:
        try:
            return re.search(r'__version__\s*=\s*"([^"]+)"', (self.target / "pacman_ai/__init__.py").read_text(encoding="utf-8")).group(1)
        except (OSError, AttributeError):
            return __version__

    def apply(self, zip_path: str | Path, allow_downgrade: bool = False, say=print) -> dict:
        info = self.check(zip_path)
        if not info["newer"] and not allow_downgrade:
            raise UpdateError(f"this zip is v{info['version']} and you're on v{info['current']}. "
                              "Use --allow-downgrade if you really want to go back.")
        say(f"updating v{info['current']} -> v{info['version']} ({info['files']} files)")
        point = self._save_point()
        say(f"saved a rollback point: {point.name}")
        with tempfile.TemporaryDirectory(prefix="pm-stage-") as stage:
            stage_p = Path(stage)
            with zipfile.ZipFile(zip_path) as zf:
                for i in zf.infolist():
                    if i.filename.startswith(info["root"]) and not i.is_dir():
                        rel = i.filename[len(info["root"]):]
                        if rel.split("/")[0] in ALL_DIRS or rel in EXTRA_FILES:
                            dest = stage_p / rel
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(zf.read(i))
            say("checking the new code for errors...")
            _compile_all(stage_p)
            ok, detail = self.smoke(stage_p)
            if not ok:
                raise UpdateError(f"the new version failed its start-up test, so I did NOT install it. ({detail})")
            say("new version passed its start-up test - installing")
            self._install_tree(stage_p)
            self._install_extras(stage_p)
        ok, detail = self.smoke(self.target)
        if not ok:
            say("the installed copy failed its check - rolling back")
            self._restore_point(point)
            raise UpdateError(f"update failed after install and was rolled back to v{info['current']}. ({detail})")
        (self.points.parent / "update_log.json").write_text(json.dumps(
            {"from": info["current"], "to": info["version"], "time": time.time(), "rollback_point": point.name}), encoding="utf-8")
        if self.on_done:
            try:
                self.on_done()
            except Exception:  # noqa: BLE001
                pass
        say(f"done. Now on v{info['version']}. Restart Pakman (and `systemctl --user restart pacman-daemon` if you use the service). "
            f"Undo with: pacman-ai update --rollback")
        return {"from": info["current"], "to": info["version"], "rollback_point": point.name}

    def rollback(self, name: str | None = None, say=print) -> str:
        pts = self.list_points()
        if not pts:
            raise UpdateError("there are no rollback points yet (one is saved before every update)")
        pick = next((p for p in pts if p["name"] == name), None) if name else pts[0]
        if pick is None:
            raise UpdateError("no such rollback point. Available: " + ", ".join(p["name"] for p in pts))
        d = self.points / pick["name"]
        # keep a point of what we're replacing so even a rollback can be undone
        self._save_point()
        self._restore_point(d)
        ok, detail = self.smoke(self.target)
        if not ok:
            raise UpdateError(f"restored {pick['name']} but it failed its check: {detail}")
        say(f"rolled back to v{pick['version']} ({pick['name']}). Restart Pakman.")
        return pick["version"]
