"""Debugger: runs a script in the sandbox (or reads a pasted error), parses the traceback, shows the failing
source lines and gives targeted hints. The AI brain then reasons over this structured report."""
from __future__ import annotations

from ..compat import python_cmd

import os
import re
from pathlib import Path

FRAME = re.compile(r'File "(.+?)", line (\d+), in (.+)')
EXC = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)): ?(.*)$", re.M)

HINTS = {
    "ModuleNotFoundError": "A module isn't installed or is misnamed. Check spelling; install with `pip install <pkg>` (or `sudo apt install python3-<pkg>` on Kali) inside the right environment.",
    "ImportError": "The module exists but the name couldn't be imported - check for a version mismatch or a circular import.",
    "NameError": "A variable/function is used before it's defined or is misspelled. Check scope and import statements.",
    "AttributeError": "The object doesn't have that attribute - often a None where an object was expected, or a wrong type.",
    "KeyError": "The dict has no such key. Use .get(key, default) or check the key exists first.",
    "IndexError": "List index out of range - check the length before indexing, or an off-by-one in a loop.",
    "TypeError": "Wrong type or wrong number of arguments - compare the call with the function signature.",
    "ValueError": "Right type, wrong value - validate/convert the input before using it.",
    "ZeroDivisionError": "A divisor is zero - guard the division.",
    "FileNotFoundError": "The path doesn't exist relative to the working directory - print os.getcwd() and use absolute paths.",
    "PermissionError": "No permission for that path - check ownership/mode; avoid sudo unless truly needed.",
    "RecursionError": "Infinite or very deep recursion - check the base case.",
    "SyntaxError": "Syntax problem on or just before the reported line (unclosed bracket/quote, missing colon).",
    "IndentationError": "Mixed tabs/spaces or wrong indentation near the reported line.",
    "UnicodeDecodeError": "File isn't UTF-8 - open with encoding=... or errors='replace'.",
    "JSONDecodeError": "The text isn't valid JSON - print the raw input to see what you actually received.",
    "ConnectionRefusedError": "Nothing is listening on that host/port - is the service running?",
    "TimeoutError": "The operation took too long - raise the timeout or check the network/service.",
    "KeyboardInterrupt": "The script was interrupted (or hit the sandbox time limit).",
    "MemoryError": "Ran out of memory - process in chunks or use generators.",
}


def parse_traceback(text: str) -> dict:
    frames = [{"file": m.group(1), "line": int(m.group(2)), "func": m.group(3).strip()} for m in FRAME.finditer(text)]
    excs = EXC.findall(text)
    exc_type, message = excs[-1] if excs else ("", "")
    return {"exception": exc_type.split(".")[-1], "message": message.strip(), "frames": frames}


def source_context(file: str, line: int, radius: int = 3) -> str:
    try:
        lines = Path(file).read_text(errors="replace", encoding="utf-8").splitlines()
    except OSError:
        return ""
    lo, hi = max(0, line - 1 - radius), min(len(lines), line + radius)
    return "\n".join(f"{'>>' if i + 1 == line else '  '} {i + 1:4} | {lines[i]}" for i in range(lo, hi))


def explain(text: str, project_root: str | None = None) -> str:
    info = parse_traceback(text)
    if not info["exception"]:
        tail = "\n".join(text.strip().splitlines()[-12:])
        return f"No Python traceback found. Last output:\n{tail}"
    out = [f"{info['exception']}: {info['message']}"]
    frames = info["frames"]
    mine = [f for f in frames if os.path.exists(f["file"]) and "site-packages" not in f["file"] and "/usr/lib" not in f["file"]] or frames
    if frames:
        out.append("Call chain: " + " -> ".join(f"{os.path.basename(f['file'])}:{f['line']} {f['func']}()" for f in frames[-6:]))
    if mine:
        f = mine[-1]
        ctx = source_context(f["file"], f["line"])
        out.append(f"\nFailing line ({f['file']}:{f['line']} in {f['func']}):\n{ctx}" if ctx else f"\nFailing frame: {f['file']}:{f['line']}")
    hint = HINTS.get(info["exception"])
    if hint:
        out.append(f"\nLikely cause: {hint}")
    mod = re.search(r"No module named '([\w.]+)'", info["message"])
    if mod:
        out.append(f"Missing module: {mod.group(1).split('.')[0]}")
    return "\n".join(out)


def run_and_debug(sandbox, path: str, args: str = "", timeout: float = 30, network: bool = False) -> str:
    import shlex
    p = Path(os.path.expanduser(path)).resolve()
    if not p.is_file():
        raise FileNotFoundError(str(p))
    runner = {".py": [python_cmd()], ".sh": ["bash"], ".js": ["node"]}.get(p.suffix)
    if not runner:
        raise ValueError(f"don't know how to run {p.suffix} files")
    res = sandbox.run(runner + [str(p)] + shlex.split(args), timeout=timeout, network=network,
                      ro=[str(p.parent)], mem_mb=None if runner[0] == "node" else 1024)
    head = f"ran {p.name} in sandbox '{res.mode}': exit {res.rc}" + (" (TIMED OUT)" if res.timed_out else "")
    if res.ok:
        return f"{head}\n--- output ---\n{res.stdout.strip()[-2500:] or '(no output)'}"
    return f"{head}\n--- stdout ---\n{res.stdout.strip()[-1200:]}\n--- analysis ---\n{explain(res.stderr)}"
