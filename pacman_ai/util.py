"""Small shared helpers: secret redaction, truncation, subprocess shortcuts."""
from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
import threading
import time

_SECRETS: set[str] = set()
_lock = threading.Lock()
_PATTERNS = [re.compile(p) for p in (
    r"sk-ant-[A-Za-z0-9_\-]{16,}",
    r"sk-[A-Za-z0-9]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{30,}",
    r"AKIA[0-9A-Z]{16}",
    r"xox[baprs]-[A-Za-z0-9\-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
)]


def register_secret(value: str | None) -> None:
    if value and len(value) >= 6:
        with _lock:
            _SECRETS.add(value)


def clear_secrets() -> None:
    with _lock:
        _SECRETS.clear()


def redact(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    with _lock:
        secrets = sorted(_SECRETS, key=len, reverse=True)
    for s in secrets:
        text = text.replace(s, "[REDACTED]")
    for pat in _PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


def deep_redact(obj):
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: deep_redact(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [deep_redact(v) for v in obj]
    return obj


def truncate(s: str, n: int = 4000) -> str:
    s = s if isinstance(s, str) else str(s)
    if len(s) <= n:
        return s
    keep = n // 2
    return s[:keep] + f"\n...[{len(s) - n} chars truncated]...\n" + s[-keep:]


def now() -> float:
    return time.time()


def iso(ts: float | None = None) -> str:
    return dt.datetime.fromtimestamp(ts or time.time()).strftime("%Y-%m-%d %H:%M:%S")


def have(cmd: str) -> str | None:
    return shutil.which(cmd)


def sh(cmd: list[str], timeout: float = 10, cwd: str | None = None) -> tuple[int, str]:
    """Run a command (no shell); returns (returncode, combined output). Never raises."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except (OSError, ValueError) as e:
        return 127, str(e)


def try_lock(name: str):
    """Non-blocking exclusive lock (so only one PacMan process runs a given background service).
    Returns the open file (keep a reference!) or None if another process holds it."""
    from . import paths
    from .compat import try_lock_file
    return try_lock_file(paths.file(f"{name}.lock"))


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PB"


def short(obj, n: int = 160) -> str:
    s = str(obj).replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"
