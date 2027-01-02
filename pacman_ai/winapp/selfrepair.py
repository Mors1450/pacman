"""Self-repair: notice that the last run ended badly, and quietly fix what can be fixed at every start."""
from __future__ import annotations

import time

from .. import paths


def _marker():
    return paths.file("running.marker")


def begin() -> bool:
    """Call at start. Returns True if the previous run did not shut down cleanly (crash, power loss, killed)."""
    m = _marker()
    crashed = m.exists()
    try:
        m.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass
    return crashed


def end() -> None:
    try:
        _marker().unlink(missing_ok=True)
    except OSError:
        pass


def startup_check(app, gui=None) -> list[str]:
    """Cheap checks and safe repairs. Never raises; returns what it did, for the activity log."""
    done: list[str] = []
    try:
        if gui is not None and app.cfg.get("audio.input_device", "auto") not in ("auto", "", None):
            from . import audio
            ins = audio.list_devices().get("inputs") or []
            known = {str(d.get("name", "")) for d in ins} | {str(d.get("index")) for d in ins}
            want = str(app.cfg.get("audio.input_device"))
            if known and want not in known:                       # the saved mic was unplugged: follow Windows' choice instead
                gui.fix({"fix": "audio_auto"})
                done.append(f"saved microphone '{want}' is gone: using the Windows default")
    except Exception as e:  # noqa: BLE001
        done.append(f"audio check skipped: {str(e)[:80]}")
    try:
        integ = app.securitypass.integrity
        if not integ.store.exists():                              # first run only: never re-bless files that changed later
            integ.baseline()
            done.append("recorded a fingerprint of Pakman's files (later tampering will show on the Security page)")
    except Exception as e:  # noqa: BLE001
        done.append(f"file fingerprint skipped: {str(e)[:80]}")
    try:
        if app.db.one("PRAGMA quick_check")["quick_check"] != "ok":
            done.append("database reported a problem: a backup copy is kept before any repair")
    except Exception:  # noqa: BLE001
        pass
    return done
