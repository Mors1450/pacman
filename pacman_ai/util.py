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
# (kind shown to people, pattern). Covers the key formats of the providers Pakman connects to, plus common tokens. A value
# saved in the Vault is redacted by its exact text as well (register_secret), whatever its shape.
_SECRET_FORMS = (
    ("an Anthropic API key", r"sk-ant-[A-Za-z0-9_\-]{16,}"),
    ("an API key (sk-...)", r"sk-(?:proj|or-v1|or|svcacct|admin)-[A-Za-z0-9_\-]{16,}"),        # OpenAI project/service keys, OpenRouter
    ("an API key (sk-...)", r"sk-[A-Za-z0-9]{20,}"),                                          # OpenAI legacy, DeepSeek
    ("a GitHub token", r"gh[pousr]_[A-Za-z0-9]{30,}"),
    ("a GitHub token", r"github_pat_[A-Za-z0-9_]{40,}"),
    ("an AWS access key", r"AKIA[0-9A-Z]{16}"),
    ("a Slack token", r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
    ("a private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ("a Google API key", r"AIza[0-9A-Za-z_\-]{35}"),
    ("an xAI API key", r"xai-[A-Za-z0-9]{20,}"),
    ("a Groq API key", r"gsk_[A-Za-z0-9]{20,}"),
    ("a Hugging Face token", r"hf_[A-Za-z0-9]{30,}"),
    ("a Stripe key", r"(?:sk|rk)_live_[A-Za-z0-9]{20,}"),
    ("a Telegram bot token", r"\b\d{8,10}:AA[A-Za-z0-9_\-]{30,}\b"),
    ("a sign-in token (JWT)", r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    ("a bearer token", r"(?i)(?<=\bbearer )[A-Za-z0-9._~+/\-]{20,}=*"),
    ("a password in a web address", r"(?i)(?<=://)[^/\s:@]{1,64}:[^/\s@]{1,128}(?=@)"),
)
_PATTERNS = [re.compile(p) for _k, p in _SECRET_FORMS]
_KINDS = tuple(k for k, _p in _SECRET_FORMS)


def secret_kinds(text: str) -> list[str]:
    """Which kinds of secret appear in `text` - never the values. Includes any value held in Pakman's Vault this session."""
    if not isinstance(text, str):
        text = str(text)
    found = []
    for kind, pat in zip(_KINDS, _PATTERNS):
        if pat.search(text) and kind not in found and not (kind == "an API key (sk-...)" and "an Anthropic API key" in found):
            found.append(kind)
    with _lock:
        held = [v for v in _SECRETS if len(v) >= 8]
    if any(v in text for v in held):
        found.append("a value from your Vault")
    return found


def new_secrets(before: str, after: str) -> list[str]:
    """Secret kinds that `after` has and `before` didn't (a change that ADDS a secret; one already there isn't new)."""
    old = set(secret_kinds(before or ""))
    return [k for k in secret_kinds(after) if k not in old]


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
    """Non-blocking exclusive lock (so only one Pakman process runs a given background service).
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


ZIP_MEMBER_LIMIT = 64 * 1024 * 1024


def zip_read(z, member, limit: int = ZIP_MEMBER_LIMIT, budget: list | None = None) -> bytes:
    """Read one member of a .docx/.pptx/.xlsx (a zip) without letting a zip bomb expand into gigabytes (blueprint 365).
    The size the member declares is checked first (CPython's zipfile never returns more than that), and `budget`, a
    one-item list of bytes still allowed, caps the total over several members."""
    info = member if hasattr(member, "file_size") else z.getinfo(member)
    if info.file_size > limit:
        raise ValueError(f"'{info.filename}' inside this file would expand to {info.file_size // (1024 * 1024)} MB - "
                         "too big to open safely (it may be a zip bomb)")
    if budget is not None:
        if info.file_size > budget[0]:
            raise ValueError("this file's parts would expand to more than "
                             f"{ZIP_MEMBER_LIMIT // (1024 * 1024)} MB in total - too big to open safely (it may be a zip bomb)")
        budget[0] -= info.file_size
    return z.read(info)
