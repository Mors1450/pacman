"""'Fix this error on my screen': read the screen, pull out the error, and diagnose it with what Pakman knows about common failures."""
from __future__ import annotations

import re

_ERR = re.compile(r"(error|exception|traceback|failed|fatal|cannot|can't|not found|denied|undefined|unexpected|refused|timed out|0x[0-9a-f]{6,}|errno)", re.I)
_NOISE = re.compile(r"^\W*$")


def extract_error(text: str, context: int = 3, max_lines: int = 30) -> str:
    """The lines around the most error-looking part of some screen text."""
    lines = [l.rstrip() for l in text.splitlines() if not _NOISE.match(l)]
    hits = [i for i, l in enumerate(lines) if _ERR.search(l)]
    if not hits:
        return ""
    start = max(0, hits[0] - context)
    end = min(len(lines), hits[-1] + context + 1)
    if end - start > max_lines:                                  # keep the end of a long traceback: that is where the real error is
        start = end - max_lines
    return "\n".join(lines[start:end])


def diagnose(text: str) -> str:
    from . import debugger
    err = extract_error(text)
    if not err:
        return "I can't see an error on the screen right now."
    if "Traceback" in err or re.search(r"^\w+(?:Error|Exception):", err, re.M):
        d = debugger.explain(err)
        if "No Python traceback" not in d:
            return "What's on your screen:\n" + err[-600:] + "\n\n" + d
    extra = []
    low = err.lower()
    if "is not recognized" in low or "command not found" in low:
        extra.append("That program isn't installed or isn't on your PATH. Install it, or open a new terminal after installing.")
    if "permission denied" in low or "access is denied" in low:
        extra.append("Permission problem: run it as administrator or check that the file isn't open in another program.")
    if "econnrefused" in low or "connection refused" in low:
        extra.append("Nothing is listening at that address. Start the server first, or check the port.")
    if "module not found" in low or "cannot find module" in low or "no module named" in low:
        extra.append("A package is missing. Install it (pip install / npm install) and run again.")
    if "syntaxerror" in low or "unexpected token" in low:
        extra.append("A typo in the code: look at the line shown and the one above it for a missing bracket, quote or colon.")
    return "What's on your screen:\n" + err[-600:] + ("\n\n" + "\n".join(extra) if extra else "\n\n(Ask me to explain it and I'll work through it with you.)")
