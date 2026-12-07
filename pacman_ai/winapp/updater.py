"""Application updater. Checks a small JSON manifest, downloads the new Pakman-Setup.exe, VERIFIES its SHA-256, then runs it silently.
The installer replaces program files only; settings, memory, conversations and projects live in %APPDATA%\\Pakman and are never touched.

Manifest (host it anywhere over HTTPS, e.g. a GitHub release asset):
    {"version": "3.17.0", "url": "https://.../Pakman-Setup.exe", "sha256": "<64 hex>", "notes": "what's new"}"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from .. import __version__
from ..compat import CREATE_NO_WINDOW


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4]) or (0,)


def check(url: str, current: str = __version__, timeout: float = 10.0, opener=urllib.request.urlopen) -> dict:
    """{"available": bool, "version", "url", "sha256", "notes"} or {"error": ...}."""
    if not url:
        return {"error": "no update source set (Settings > Updates)"}
    if not url.lower().startswith("https://"):
        return {"error": "the update source must be an https:// address"}
    try:
        with opener(url, timeout=timeout) as r:
            m = json.loads(r.read(200_000).decode("utf-8", "replace"))
    except (OSError, ValueError) as e:
        return {"error": f"couldn't reach the update source ({e})"}
    try:
        ver, dl, sha = str(m["version"]), str(m["url"]), str(m["sha256"]).lower()
    except KeyError as e:
        return {"error": f"the update manifest is missing {e}"}
    if not dl.lower().startswith("https://") or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return {"error": "the update manifest isn't valid (needs an https url and a sha256)"}
    return {"available": parse_version(ver) > parse_version(current), "version": ver, "url": dl, "sha256": sha, "notes": str(m.get("notes", ""))[:500]}


def download(url: str, sha256: str, dest_dir: Path | None = None, opener=urllib.request.urlopen, max_bytes: int = 600_000_000) -> Path:
    """Download and verify. Raises ValueError (and deletes the file) if the hash doesn't match, so a tampered installer is never run."""
    d = Path(dest_dir or tempfile.mkdtemp(prefix="pacman-update-"))
    d.mkdir(parents=True, exist_ok=True)
    out = d / "Pakman-Setup.exe"
    h = hashlib.sha256()
    n = 0
    with opener(url, timeout=60) as r, open(out, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            n += len(chunk)
            if n > max_bytes:
                f.close()
                out.unlink(missing_ok=True)
                raise ValueError("the download is too large")
            h.update(chunk)
            f.write(chunk)
    if h.hexdigest() != sha256.lower():
        out.unlink(missing_ok=True)
        raise ValueError("the downloaded installer doesn't match its published checksum - not installing it")
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_installer(path: Path, silent: bool = True) -> None:
    """Start the installer and let it close/restart Pakman. /SILENT shows a progress bar only; /CLOSEAPPLICATIONS + /RESTARTAPPLICATIONS are Inno Setup flags."""
    args = [str(path)] + (["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/NOCANCEL"] if silent else [])
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
