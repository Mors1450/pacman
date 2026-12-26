"""'Find my microphone': listen on every real mic at once while the user talks, pick the one that actually hears them, and set it up."""
from __future__ import annotations

import json
import subprocess

from ..compat import CREATE_NO_WINDOW


def choose(devices: list[dict], block: str = "") -> tuple[dict | None, str]:
    """Pick the best microphone from a scan. Returns (device or None, plain-words verdict). `block` = Windows' own privacy
    reason from the registry (winapp/consent.py), when it is known."""
    live = [d for d in devices if d.get("ok")]
    if not live:
        if block:
            return None, "Windows is blocking the microphone: " + block
        return None, "Windows won't let me open any microphone. Turn on 'Let desktop apps access your microphone' in Windows privacy settings."
    real = [d for d in live if not d.get("virtual")] or live
    best = max(real, key=lambda d: (d["peak"], d.get("default", False)))
    if best["peak"] < 150:
        return None, ("I opened your microphones but none of them heard you. Check that the mic isn't muted (Windows Settings > System > Sound > Input), "
                      "that desktop apps are allowed to use it (Privacy > Microphone), and that it's plugged in.")
    return best, ("good" if best["peak"] >= 1500 else "quiet" if best["peak"] >= 500 else "very quiet")


def autoconfig(app, seconds: float = 3.0, run=None) -> dict:
    """Run the scan (in the helper process), choose, save. `run` lets tests supply the scan result."""
    if run is None:
        from . import platform as P
        r = subprocess.run(P.helper_cmd("scan", "--seconds", str(seconds)), capture_output=True, text=True, timeout=seconds + 25, creationflags=CREATE_NO_WINDOW)
        try:
            data = json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"ok": False, "message": "The microphone scan didn't answer: " + (r.stderr or "no output").strip()[-160:]}
    else:
        data = run
    devices = data.get("devices", [])
    from .consent import mic_block
    best, verdict = choose(devices, mic_block() if run is None else str(data.get("block") or ""))
    heard = ", ".join(f"{d['name']} ({d['peak']})" for d in devices[:4]) or "none"
    if best is None:
        return {"ok": False, "message": verdict, "heard": heard}
    app.cfg.set("audio.input_device", best["name"])
    app.cfg.set("voice.auto_gain", True)
    if verdict in ("quiet", "very quiet"):
        app.cfg.set("voice.speech_peak", max(200, int(best["peak"] * 0.25)))          # a quiet mic needs a lower "this is speech" bar
    msg = f"Using '{best['name']}'. It heard you {verdict}ly." if verdict != "good" else f"Using '{best['name']}'. It hears you clearly."
    if verdict != "good":
        msg += " I turned on automatic mic boost and lowered the speech threshold to match."
    return {"ok": True, "message": msg, "device": best["name"], "heard": heard, "restart": True}
