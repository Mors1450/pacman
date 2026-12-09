"""Running skills: workflow plans (no execution here) and code skills inside the Windows sandbox.

Code skills never run in Pakman's own process. They are copied to a fresh scratch folder and started by dev/sandbox.py, which
puts the process in a Windows Job Object (memory and process caps, no clipboard/desktop/shutdown access, everything ended when
the run finishes) with a cleaned environment (no API keys). The parameters are handed over as a JSON file, never on a command
line. What the sandbox does NOT do (and the review screen says so): isolate files or the network.
"""
from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path, PurePosixPath

from .. import paths
from . import manifest as M

INPUT_FILE = "pakman_input.json"


def plan_workflow(man: dict, values: dict) -> list[dict]:
    """The exact tool calls a workflow would make with these parameter values. Raises ManifestError if any step is out of scope."""
    perms = man.get("permissions") or []
    plan = []
    for i, st in enumerate(man.get("steps") or [], 1):
        tool = st["tool"]
        if not M.permitted(tool, perms):
            raise M.ManifestError(f"step {i}: '{tool}' is outside the skill's declared permissions - denied")
        plan.append({"step": i, "tool": tool, "args": M.render_args(st.get("args") or {}, values), "note": st.get("note", "")})
    return plan


def code_argv(man: dict) -> list[str]:
    ent = man["entry"]
    f = str(PurePosixPath(ent["file"]))
    if ent["language"] == "python":
        from ..compat import python_cmd
        return [python_cmd(), "-I", "-B", f, INPUT_FILE]          # -I: ignore user site-packages and PYTHON* variables
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", f, INPUT_FILE]


def exec_code(sandbox, root: Path, man: dict, values: dict):
    """Run a code skill's entry in the sandbox with `values`. Returns dev.sandbox.RunResult."""
    if sandbox is None:
        raise RuntimeError("the sandbox is not available, so code skills can't run")
    if M.CODE_PERMISSION not in (man.get("permissions") or []):
        raise M.ManifestError("this skill did not declare code.execute - not run")
    work = paths.sub("sandbox") / ("skill-" + uuid.uuid4().hex[:10])
    try:
        for rel, p in M.list_files(Path(root)):
            t = work / Path(*PurePosixPath(rel).parts)
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, t)
        work.mkdir(parents=True, exist_ok=True)
        (work / INPUT_FILE).write_text(json.dumps(values), encoding="utf-8")
        ent = man["entry"]
        return sandbox.run(code_argv(man), timeout=float(ent.get("timeout", 20)), cwd=work, mem_mb=int(ent.get("mem_mb", 512)))
    finally:
        from .sources import rmtree
        rmtree(work)


def run_tests(man: dict, root: Path, sandbox=None, registry=None) -> list[dict]:
    """The skill's own test cases. Workflows are checked as plans (nothing is executed); code runs in the sandbox."""
    out = []
    for i, t in enumerate(man.get("tests") or [], 1):
        name = t.get("name") or f"test {i}"
        try:
            values = M.bind_params(man, t.get("params") or {})
            if man["kind"] == "workflow":
                plan = plan_workflow(man, values)
                tools = [p["tool"] for p in plan]
                problems = []
                if t.get("expect_tools") and tools != t["expect_tools"]:
                    problems.append(f"planned {tools}, expected {t['expect_tools']}")
                if registry is not None:
                    problems += [f"no tool '{x}' here" for x in tools if registry.get(x) is None]
                text = json.dumps(plan)
                ok = not problems
            elif man["kind"] == "code":
                r = exec_code(sandbox, root, man, values)
                text, ok, problems = r.stdout, r.ok == t.get("expect_ok", True), []
                if not ok:
                    problems.append(f"exit {r.rc}{' (timed out)' if r.timed_out else ''}: {r.stderr.strip()[-200:]}")
            else:
                text, ok, problems = man.get("instructions", ""), True, []
            for want in t.get("expect_contains") or []:
                if want not in text:
                    ok = False
                    problems.append(f"output lacks {want!r}")
            out.append({"name": name, "ok": ok and not problems, "detail": "; ".join(problems) or "passed"})
        except Exception as e:  # noqa: BLE001 - a broken test case is a failed test, not a crash
            out.append({"name": name, "ok": False, "detail": f"{type(e).__name__}: {e}"[:300]})
    return out
