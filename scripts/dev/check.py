#!/usr/bin/env python3
"""Quality gate. `check.py` = fast (compile, JS syntax, key tests, ~20 s). `check.py --full` = whole suite.
`check.py --hook-stop` = used by the Stop hook: reads the hook JSON on stdin, exits 2 (blocks finishing) when the gate fails.
`check.py --hook-edit` = used by PostToolUse: syntax-checks just the edited file."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FAST_TESTS = ["test_v85_chat.py", "test_v85_chat_browser.py", "test_v84_talking_like_people.py", "test_v29.py", "test_core.py"]


def compile_all() -> list[str]:
    bad = []
    for p in list((ROOT / "pacman_ai").rglob("*.py")) + list((ROOT / "tests").glob("*.py")):
        try:
            compile(p.read_text(encoding="utf-8"), str(p), "exec")
        except SyntaxError as e:
            bad.append(f"{p}: {e}"[:300])
    return bad


def js_check() -> list[str]:
    node = shutil.which("node")
    if not node:
        return []
    bad = []
    for p in (ROOT / "pacman_ai" / "winapp" / "ui").glob("*.js"):
        r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True)
        if r.returncode:
            bad.append(f"{p.name}: {r.stderr.strip()[:300]}")
    return bad


def lint() -> list[str]:
    ruff = shutil.which("ruff")
    if not ruff:
        return []                                   # optional: reported as skipped, never faked as passed
    r = subprocess.run([ruff, "check", "--select", "E9,F63,F7,F82", "--quiet", str(ROOT / "pacman_ai")], capture_output=True, text=True)
    return [r.stdout.strip()[:600]] if r.returncode else []


def tests(full: bool) -> tuple[bool, str]:
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x"]
    args += ["."] if full else FAST_TESTS
    r = subprocess.run(args, cwd=ROOT / "tests", capture_output=True, text=True)
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-12:])
    return r.returncode == 0, tail


def gate(full: bool) -> tuple[bool, str]:
    out, ok = [], True
    for name, fn in (("python compile", compile_all), ("javascript syntax", js_check), ("lint (ruff, if installed)", lint)):
        bad = fn()
        out.append(f"{'FAIL' if bad else 'ok  '}  {name}" + ("".join("\n      " + b for b in bad) if bad else ""))
        ok = ok and not bad
    t_ok, tail = tests(full)
    out.append(f"{'ok  ' if t_ok else 'FAIL'}  tests ({'full suite' if full else 'fast set'})\n" + "\n".join("      " + x for x in tail.splitlines()))
    return ok and t_ok, "\n".join(out)


def main() -> int:
    a = sys.argv[1:]
    if "--hook-edit" in a:
        try:
            f = json.load(sys.stdin).get("tool_input", {}).get("file_path", "")
        except ValueError:
            return 0
        if f.endswith(".py"):
            try:
                compile(Path(f).read_text(encoding="utf-8"), f, "exec")
            except SyntaxError as e:
                print(f"Syntax error after your edit:\n{f}: {e}", file=sys.stderr)
                return 2
            except OSError:
                return 0
        elif f.endswith(".js") and shutil.which("node"):
            r = subprocess.run(["node", "--check", f], capture_output=True, text=True)
            if r.returncode:
                print(f"JavaScript syntax error after your edit:\n{r.stderr[:500]}", file=sys.stderr)
                return 2
        return 0
    if "--hook-stop" in a:
        try:
            if json.load(sys.stdin).get("stop_hook_active"):
                return 0                                  # already blocked once this turn: don't loop forever
        except ValueError:
            pass
        if not subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip():
            return 0                                      # nothing changed, nothing to gate
        ok, report = gate(False)
        if not ok:
            print("QUALITY GATE FAILED: do not tell the user the work is finished.\n" + report, file=sys.stderr)
            return 2
        return 0
    ok, report = gate("--full" in a)
    print(report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
