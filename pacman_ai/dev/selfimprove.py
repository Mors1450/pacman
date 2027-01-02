"""Self-improvement engine. Pakman can propose improvements to its own code and write new plugins - but under
hard guard-rails:

  1. It can NEVER modify the security layer, the tool registry, the vault, backups, this engine, the config
     system or the wiring (PROTECTED below). Those only change when *you* change them.
  2. Every proposal is built in a *staged copy*, compile-checked and run against the unit tests in the sandbox.
  3. The diff is shown to you, with a warning for any new capability (subprocess, network, eval, file writes...).
  4. Applying needs your approval (high-risk), takes a snapshot first, and auto-rolls-back if the result won't compile.
  5. `rollback` restores the pre-improvement snapshot at any time.
New plugins are written disabled; you review and enable them (they're hash-pinned once enabled).
"""
from __future__ import annotations

from ..compat import python_cmd

import difflib
import json
import py_compile
import re
import shutil
import tempfile
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths

PROTECTED = (
    "security/", "ext/registry.py", "ext/vault.py", "ext/plugins.py", "dev/selfimprove.py", "dev/backup.py",
    "config.py", "app.py", "tools.py", "paths.py", "cli.py", "__main__.py", "db.py",
)
NEW_CAPABILITY = re.compile(r"\b(subprocess|os\.system|os\.popen|eval\(|exec\(|__import__|ctypes|socket|urllib|requests|"
                            r"shutil\.rmtree|os\.remove|os\.unlink|os\.chmod|open\([^)]*['\"][wa]b?['\"])")
MAX_FILE = 80_000


@dataclass
class Proposal:
    id: str
    target: str
    goal: str
    rationale: str
    old: str
    new: str
    diff: str
    warnings: list[str] = field(default_factory=list)
    tested: bool = False
    test_report: str = ""


class SelfImprover:
    def __init__(self, cfg, router, backups, sandbox, audit, bus):
        self.cfg, self.router, self.backups, self.sandbox, self.audit, self.bus = cfg, router, backups, sandbox, audit, bus
        self.pending: dict[str, Proposal] = {}

    # ---- helpers
    @staticmethod
    def is_protected(rel: str) -> bool:
        return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in PROTECTED)

    @staticmethod
    def _dest(rel: str) -> Path:
        """Where an improved module is written. Running from source: in place. Packaged app: the overlay folder (see overlay.py)."""
        return (paths.overlay_root() / "pacman_ai" / rel) if paths.frozen() else (paths.PKG_DIR / rel)

    def _resolve(self, target: str) -> tuple[Path, str]:
        root = paths.source_root().resolve()
        p = Path(target)
        if not p.is_absolute():
            p = root / target.removeprefix("pacman_ai/")
        p = p.resolve()
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            raise PermissionError("self-improvement is limited to Pakman's own package files")
        if paths.frozen() and self._dest(rel).is_file():
            p = self._dest(rel)                       # the already-improved version is the one to build on
        if not p.is_file() or p.suffix != ".py":
            raise FileNotFoundError(f"{rel} is not a Python module of Pakman")
        if self.is_protected(rel):
            raise PermissionError(f"{rel} is protected - the self-improvement engine may never modify it")
        return p, rel

    # ---- propose
    def propose(self, goal: str, target: str) -> Proposal:
        path, rel = self._resolve(target)
        old = path.read_text(encoding="utf-8")
        if len(old) > MAX_FILE:
            raise ValueError(f"{rel} is too large to rewrite safely ({len(old)} chars)")
        system = ("You are a careful senior Python engineer improving one module of Pakman, a local AI assistant. "
                  "Keep every public function/class name and signature unchanged so other modules keep working. "
                  "Make the smallest change that achieves the goal. Do not add new network, subprocess, eval or "
                  "file-deletion behaviour unless the goal explicitly requires it.\n"
                  "Reply in this exact format:\nRATIONALE: <one or two sentences>\n```python\n<the COMPLETE new file>\n```")
        msg = f"GOAL: {goal}\n\nFILE: {rel}\n```python\n{old}\n```"
        comp = self.router.complete([{"role": "user", "content": msg}], system, hint="hard", max_tokens=8000, temperature=0.2)
        if comp.backend == "offline":
            raise RuntimeError("improving my code needs my AI engine (Ollama) running - open the AI model page and press Start")
        m = re.search(r"```(?:python)?\n(.*?)```", comp.text, re.S)
        if not m:
            raise RuntimeError("the model didn't return a code block; try again")
        new = m.group(1)
        rat = re.search(r"RATIONALE:\s*(.+)", comp.text)
        diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{rel}", f"b/{rel}", n=2))
        warnings = []
        added = "\n".join(l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
        for cap in sorted({m.group(1) for m in NEW_CAPABILITY.finditer(added)} - {m.group(1) for m in NEW_CAPABILITY.finditer(old)}):
            warnings.append(f"NEW CAPABILITY introduced: {cap}")
        changed = sum(1 for l in diff.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---")))
        if changed > max(60, len(old.splitlines()) * 0.6):
            warnings.append(f"large rewrite ({changed} changed lines) - review carefully")
        prop = Proposal(uuid.uuid4().hex[:8], rel, goal, rat.group(1).strip() if rat else "(none given)", old, new, diff, warnings)
        self.pending[prop.id] = prop
        self.audit.log("self_improve_proposed", id=prop.id, target=rel, goal=goal[:200], warnings=warnings)
        return prop

    # ---- evaluate in a staged copy
    def evaluate(self, prop: Proposal) -> tuple[bool, str]:
        with tempfile.TemporaryDirectory(prefix="pacman-stage-") as tmp:
            stage = Path(tmp)
            shutil.copytree(paths.source_root(), stage / "pacman_ai", ignore=shutil.ignore_patterns("__pycache__"))
            if paths.frozen() and (paths.overlay_root() / "pacman_ai").is_dir():
                shutil.copytree(paths.overlay_root() / "pacman_ai", stage / "pacman_ai", ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
            tests = (paths.source_root().parent / "tests") if paths.frozen() else paths.PROJECT_DIR / "tests"
            if tests.is_dir():
                shutil.copytree(tests, stage / "tests", ignore=shutil.ignore_patterns("__pycache__"))
            target = stage / "pacman_ai" / prop.target
            target.write_text(prop.new, encoding="utf-8")
            try:
                py_compile.compile(str(target), doraise=True)
            except py_compile.PyCompileError as e:
                prop.tested, prop.test_report = True, f"does not compile: {e.msg}"
                return False, prop.test_report
            if not (stage / "tests").is_dir():
                prop.tested, prop.test_report = True, "compiles, but no tests were available to run"
                return True, prop.test_report
            argv = ([sys.executable, "--pm-helper", "unittest"] if paths.frozen() else [python_cmd(), "-m", "unittest", "discover", "-f", "-s", "tests"])  # -f: the first failure already rejects it
            res = self.sandbox.run(argv, timeout=600 if paths.frozen() else 480,
                                   cwd=stage, rw=[str(stage)], mem_mb=None,
                                   env={"PYTHONPATH": str(stage), "PACMAN_HOME": str(stage / "home")})
            prop.tested = True
            tail = (res.stderr or res.stdout).strip()[-1500:]
            prop.test_report = f"unit tests {'PASSED' if res.ok else 'FAILED'} (sandbox: {res.mode})\n{tail}"
            return res.ok, prop.test_report

    # ---- apply / rollback
    def apply(self, prop_id: str) -> str:
        prop = self.pending.get(prop_id)
        if not prop:
            raise KeyError(f"no pending proposal '{prop_id}'")
        if not prop.tested:
            raise RuntimeError("evaluate the proposal first")
        if "FAILED" in prop.test_report or "does not compile" in prop.test_report:
            raise RuntimeError("refusing to apply a proposal that failed its tests")
        path, rel = self._resolve(prop.target)
        if path.read_text(encoding="utf-8") != prop.old:
            raise RuntimeError("the file changed since this proposal was made; propose again")
        snap = self.backups.snapshot("pre-improve")
        path = self._dest(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        if paths.frozen():                            # keep the previous overlay version so Undo is exact
            if path.is_file():
                (path.parent / (path.name + ".prev")).write_text(prop.old, encoding="utf-8")
        tmp = path.with_suffix(".py.new")
        tmp.write_text(prop.new, encoding="utf-8")
        try:
            py_compile.compile(str(tmp), doraise=True)
        except py_compile.PyCompileError as e:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"final compile check failed: {e.msg}")
        tmp.replace(path)
        self.pending.pop(prop_id, None)
        self.audit.log("self_improve_applied", id=prop_id, target=rel, snapshot=snap.name)
        self.bus.publish("self_improved", target=rel)
        return f"applied to {rel}. Snapshot {snap.name} saved - undo with: rollback. Restart Pakman to load the change."

    def rollback(self) -> str:
        snaps = [s for s in self.backups.list() if "pre-improve" in s["name"]]
        if not snaps:
            raise FileNotFoundError("no pre-improvement snapshot found")
        msg = self.backups.restore(snaps[0]["name"], "code")
        self.audit.log("self_improve_rollback", snapshot=snaps[0]["name"])
        return msg

    # ---- new plugins (written disabled)
    def new_plugin(self, name: str, description: str) -> str:
        name = re.sub(r"[^a-z0-9_]", "", name.lower())
        if not name:
            raise ValueError("plugin name must contain letters/numbers")
        pdir = paths.sub("plugins") / name
        if pdir.exists():
            raise FileExistsError(f"plugin '{name}' already exists")
        system = ("You write Pakman plugins. A plugin is one Python file defining register(api). Inside, call "
                  "api.add_tool(name, description, params_dict, function, risk=2) for each tool (names are auto-prefixed with the plugin name). "
                  "Tool functions take keyword args and return a string. Use only the standard library. "
                  "api.log(msg) and api.notify(title, msg) are available. Never read secrets or touch files outside the plugin's needs.\n"
                  "Reply with ONLY a ```python block containing the plugin file.")
        comp = self.router.complete([{"role": "user", "content": f"Plugin '{name}': {description}"}], system, hint="hard", max_tokens=4000)
        if comp.backend == "offline":
            raise RuntimeError("writing plugins needs my AI engine (Ollama) running - open the AI model page and press Start")
        m = re.search(r"```(?:python)?\n(.*?)```", comp.text, re.S)
        if not m:
            raise RuntimeError("the model didn't return a plugin; try again")
        code = m.group(1)
        pdir.mkdir(parents=True)
        (pdir / "plugin.py").write_text(code, encoding="utf-8")
        (pdir / "plugin.json").write_text(json.dumps({"name": name, "version": "0.1", "description": description[:200],
                                                      "entry": "plugin.py", "permissions": ["review the code"], "generated": True}, indent=2), encoding="utf-8")
        try:
            py_compile.compile(str(pdir / "plugin.py"), doraise=True)
            status = "compiles"
        except py_compile.PyCompileError as e:
            status = f"DOES NOT COMPILE ({e.msg})"
        self.audit.log("plugin_generated", name=name, status=status)
        return (f"plugin '{name}' written to {pdir} ({status}) and left DISABLED. Review plugin.py, then: pacman-ai plugins enable {name}")
