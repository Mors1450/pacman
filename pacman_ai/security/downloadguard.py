"""Checks each finished download (blueprint 365/408, proactive): when a browser download finishes, Pakman runs the same
local 'is this file safe?' check on programs, scripts, installers, Office files and PDFs, and only tells you when something
deserves a look (unsigned program from the internet, broken signature, macros, auto-run PDF...).

Local only: nothing is uploaded. Uses the event engine's 'download.finished' event (ReadDirectoryChangesW on Downloads, no
polling). Turn it off with security.check_downloads = false. The file name is untrusted data and is only displayed."""
from __future__ import annotations

import os

from ..winapp import filecheck

CHECKED = filecheck.RISKY_EXT | filecheck.OFFICE_ZIP | filecheck.OLE_OFFICE | {".pdf", ".zip", ".7z", ".rar"}


def verdict(path: str, check=None) -> str:
    """'' when nothing needs your attention, else the short report."""
    if os.path.splitext(path)[1].lower() not in CHECKED:
        return ""
    out = (check or filecheck.check)(path)
    return out if "Be careful" in out or "BROKEN" in out or "PROBLEM" in out else ""


def attach(app, check=None) -> int | None:
    if not app.cfg.get("security.check_downloads", True):
        return None

    def on_download(ev: dict) -> None:
        path = str((ev.get("data") or {}).get("path") or "")
        if not path or app.guardian.estopped or os.path.splitext(path)[1].lower() not in CHECKED:
            return
        try:
            v = verdict(path, check)
        except Exception as e:  # noqa: BLE001 - a check that fails must never break the event worker
            app.audit.log("download_check_failed", file=os.path.basename(path)[:120], error=type(e).__name__)
            return
        app.audit.log("download_checked", file=os.path.basename(path)[:120], warning=bool(v))
        if v:
            lines = [ln for ln in v.splitlines() if not ln.startswith("SHA-256")]
            app.notifier.send("Check this download before opening it", "\n".join(lines)[:600], "normal")

    return app.events.subscribe("download.finished", on_download, name="download safety check")
