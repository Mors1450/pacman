"""Test runner: detects the project's test framework and runs it inside the sandbox (network off)."""
from __future__ import annotations

from ..compat import python_cmd

import json
import os
import re
import shutil
from pathlib import Path
from ..paths import expand as _expand


def detect(root: Path) -> tuple[str, list[str]] | None:
    if (root / "package.json").exists():
        try:
            if "test" in json.loads((root / "package.json").read_text(encoding="utf-8")).get("scripts", {}) and shutil.which("npm"):
                return "npm", ["npm", "test", "--silent"]
        except (OSError, ValueError):
            pass
    if (root / "Cargo.toml").exists() and shutil.which("cargo"):
        return "cargo", ["cargo", "test", "--quiet"]
    if (root / "go.mod").exists() and shutil.which("go"):
        return "go", ["go", "test", "./..."]
    has_py_tests = any(root.rglob("test_*.py")) or any(root.rglob("*_test.py"))
    if has_py_tests or (root / "pytest.ini").exists() or (root / "tests").is_dir():
        try:
            import pytest  # noqa: F401
            return "pytest", [python_cmd(), "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"]
        except ImportError:
            tests = root / "tests"
            start = ["-s", "tests"] if tests.is_dir() and not (tests / "__init__.py").exists() else []   # plain test folders aren't packages
            return "unittest", [python_cmd(), "-m", "unittest", "discover", *start, "-v"]
    if (root / "Makefile").exists() and re.search(r"^test:", (root / "Makefile").read_text(errors="ignore", encoding="utf-8"), re.M):
        return "make", ["make", "test"]
    return None


def summarize(framework: str, out: str) -> str:
    if framework == "pytest":
        m = re.findall(r"(\d+) (passed|failed|error|errors|skipped)", out)
        if m:
            return ", ".join(f"{n} {w}" for n, w in m)
    if framework == "unittest":
        m = re.search(r"Ran (\d+) tests? in", out)
        res = "OK" if re.search(r"^OK", out, re.M) else ("FAILED" if "FAILED" in out else "")
        if m:
            return f"{m.group(1)} tests - {res}".strip(" -")
    return ""


def run_tests(sandbox, path: str, timeout: float = 120, network: bool = False) -> str:
    root = Path(_expand(path)).resolve()
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    found = detect(root)
    if not found:
        return f"No test framework detected in {root} (looked for pytest/unittest, npm, cargo, go, make)."
    framework, argv = found
    pythonpath = os.pathsep.join(x for x in (str(root), os.environ.get("PYTHONPATH", "")) if x)
    res = sandbox.run(argv, timeout=timeout, network=network, cwd=root, rw=[str(root)], mem_mb=None,
                      env={"PYTHONPATH": pythonpath, "PYTHONDONTWRITEBYTECODE": "1"})
    out = (res.stdout + "\n" + res.stderr).strip()
    verdict = "PASSED" if res.ok else ("TIMED OUT" if res.timed_out else "FAILED")
    summary = summarize(framework, out)
    return f"{framework}: {verdict}{' (' + summary + ')' if summary else ''}  [sandbox: {res.mode}]\n\n" + out[-3500:]
