"""Hardware test matrix (blueprint 583): what has actually been PROVEN on this PC, and when.

The project rule is "Unproven on the user's PC" until a real test ran on the user's own hardware. This keeps the record. Each
real check (the nine-step audio check today) writes its outcome per item with a timestamp. The matrix then shows every area as:
  VERIFIED     a real test on this PC passed (date shown);
  FAILED       a real test on this PC failed (with the reason);
  DETECTED     Windows reports the device, but Pakman has not exercised it;
  NOT CHECKED  nothing known yet, with what to say to check it.
Detection is never shown as verification.
"""
from __future__ import annotations

import time

# audio-check step number -> matrix item
AUDIO_ITEMS = {1: "Microphone present", 3: "Microphone captures sound", 5: "Speech recognition", 6: "Speakers present",
               7: "Speaker playback", 8: "Voice output (TTS)", 9: "Interrupting speech (barge-in)"}
HOW = {"audio": "say 'run the audio check' (Voice page)", "display": "say 'list my displays'", "bluetooth": "say 'list bluetooth devices'",
       "camera": "Pakman never turns the camera on by itself", "gpu": "say 'check my hardware'"}


class HardwareMatrix:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS hardware_results(item TEXT PRIMARY KEY, status TEXT, detail TEXT, ts REAL, source TEXT);")

    def record(self, item: str, status: str, detail: str = "", source: str = "") -> None:
        if status not in ("pass", "fail", "warn", "skip"):
            return
        self.db.run("INSERT INTO hardware_results(item,status,detail,ts,source) VALUES (?,?,?,?,?) ON CONFLICT(item) DO UPDATE SET "
                    "status=excluded.status, detail=excluded.detail, ts=excluded.ts, source=excluded.source",
                    (item, status, str(detail)[:200], time.time(), source))

    def record_audio(self, steps: list[dict]) -> None:
        for s in steps:
            item = AUDIO_ITEMS.get(int(s.get("n", 0)))
            if item and s.get("status") in ("pass", "fail", "warn"):
                self.record(item, s["status"], s.get("detail", ""), "audio check")

    def results(self) -> dict[str, dict]:
        return {r["item"]: r for r in self.db.query("SELECT * FROM hardware_results")}

    def rows(self, inventory: dict | None = None) -> list[tuple[str, str, str]]:
        """[(item, STATUS, detail)]. `inventory` = winapp/device_inventory.inventory() (what Windows reports)."""
        got = self.results()
        inv = inventory or {}
        out = []
        for item in AUDIO_ITEMS.values():
            r = got.get(item)
            if r is None:
                out.append((item, "NOT CHECKED", HOW["audio"]))
            else:
                when = time.strftime("%d %b %Y %H:%M", time.localtime(r["ts"]))
                st = {"pass": "VERIFIED", "fail": "FAILED", "warn": "UNCLEAR"}.get(r["status"], "NOT CHECKED")
                out.append((item, st, f"{r['detail']} ({r['source']}, {when})"))
        for item, key, how in (("Bluetooth devices", "bluetooth", "bluetooth"), ("Cameras", "cameras", "camera")):
            found = [d.get("name", "?") for d in inv.get(key, []) or []]
            r = got.get(item)
            if r is not None:
                when = time.strftime("%d %b %Y %H:%M", time.localtime(r["ts"]))
                out.append((item, {"pass": "VERIFIED", "fail": "FAILED"}.get(r["status"], "UNCLEAR"), f"{r['detail']} ({when})"))
            elif found:
                out.append((item, "DETECTED", ", ".join(found[:4]) + " - reported by Windows, not exercised"))
            else:
                out.append((item, "NOT CHECKED" if inv.get("supported", True) is not False else "UNKNOWN", HOW[how]))
        gpus = [d.get("name", "") for d in inv.get("displays", []) or [] if d.get("name")]   # Win32_VideoController = the GPUs
        out.append(("Graphics (GPU)", "DETECTED" if gpus else "NOT CHECKED",
                    (", ".join(gpus[:2]) + " - AI models' GPU use is unproven until a model runs on it") if gpus else HOW["gpu"]))
        return out

    def describe(self, inventory: dict | None = None) -> str:
        rows = self.rows(inventory)
        out = ["Hardware on this PC - what's proven, not just present:"]
        out += [f"  {item:<32} {st:<12} {why}" for item, st, why in rows]
        n = sum(1 for _i, st, _w in rows if st == "VERIFIED")
        out.append(f"{n} of {len(rows)} verified on this PC. DETECTED means Windows lists it; only a real test makes it VERIFIED.")
        return "\n".join(out)
