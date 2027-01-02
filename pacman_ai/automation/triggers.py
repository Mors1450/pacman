"""Event triggers: "when X happens, do Y". Conditions are checked continuously by the automation engine.

kinds   cpu_above{pct,secs} | cpu_below{pct,secs} | mem_above{pct} | disk_above{pct} | battery_below{pct} | battery_above{pct}
        file_changed{path} | file_exists{path} | process_started{name} | process_stopped{name} | alert{sev}
        (a finished download is the event download.finished - see automation/eventrules.py, fire-once rules)
params  once: true = fire one time, then the trigger removes itself ("tell me when ...")
actions notify | prompt (Pakman handles it in the background) | command
"""
from __future__ import annotations

import fnmatch
import json
import os
import time
from ..paths import expand as _expand

KINDS = {"cpu_above", "cpu_below", "mem_above", "disk_above", "battery_below", "battery_above", "file_changed", "file_exists",
         "process_started", "process_stopped", "alert", "user_returns"}


def idle_seconds() -> float | None:
    """Seconds since the last keyboard/mouse input (Windows), or None when it can't be read (then nothing fires)."""
    try:
        from ..computer.clipboard import idle_seconds as _idle
        return float(_idle())
    except Exception:  # noqa: BLE001
        return None
IN_PROGRESS = (".crdownload", ".part", ".partial", ".download", ".opdownload")


def running_processes() -> set[str]:
    """Lower-case image names of running processes - the event system's Toolhelp32 snapshot (no subprocess every 5 s).
    An empty set means it couldn't be read (never a guess). Kept apart from the process.stopped EVENT on purpose: one of
    Chrome's many processes exiting is not "Chrome closed" - an app is closed when no process with its name is left."""
    try:
        from ..intel.events import process_snapshot
        return {str(name).lower() for name, _parent in process_snapshot().values()}
    except Exception:  # noqa: BLE001 - not on Windows / snapshot failed
        return set()
ACTIONS = {"notify", "prompt", "command"}
SEV = {"info": 0, "low": 1, "medium": 2, "high": 3}


class TriggerEngine:
    def __init__(self, db, bus, audit, dispatch=None):
        self.db, self.bus, self.audit, self.dispatch = db, bus, audit, dispatch
        db.script("""CREATE TABLE IF NOT EXISTS triggers(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, params TEXT,
            action TEXT, payload TEXT, cooldown REAL DEFAULT 300, last_fired REAL DEFAULT 0, enabled INTEGER DEFAULT 1, fired INTEGER DEFAULT 0);""")
        self._state: dict[int, dict] = {}
        self.processes = running_processes                   # injectable (tests)
        self.idle = idle_seconds                             # injectable (tests)
        bus.subscribe(self._on_event)

    def add(self, name: str, kind: str, params: dict, action: str, payload: str, cooldown: float = 300) -> int:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {sorted(KINDS)}")
        if action not in ACTIONS:
            raise ValueError(f"action must be one of {sorted(ACTIONS)}")
        tid = self.db.run("INSERT INTO triggers(name,kind,params,action,payload,cooldown) VALUES (?,?,?,?,?,?)",
                          (name[:100], kind, json.dumps(params), action, payload, cooldown))
        self.audit.log("trigger_added", id=tid, kind=kind, action=action, name=name[:80])
        return tid

    def list(self) -> list[dict]:
        rows = self.db.query("SELECT * FROM triggers ORDER BY id")
        for r in rows:
            r["params"] = json.loads(r["params"])
        return rows

    def remove(self, tid: int) -> bool:
        self._state.pop(tid, None)
        return self.db.run("DELETE FROM triggers WHERE id=?", (tid,)) > 0

    def _fire(self, t: dict, detail: str) -> None:
        now = time.time()
        if now - t["last_fired"] < t["cooldown"]:
            return
        self.db.run("UPDATE triggers SET last_fired=?, fired=fired+1 WHERE id=?", (now, t["id"]))
        t["last_fired"] = now
        self.audit.log("trigger_fired", id=t["id"], name=t["name"], detail=detail[:200])
        self.bus.publish("trigger", id=t["id"], name=t["name"], detail=detail)
        if self.dispatch:
            self.dispatch(t["action"], t["payload"].replace("{detail}", detail), detail, t)
        if (t.get("params") or {}).get("once"):                # "tell me when ...": done after the first time
            self.remove(t["id"])
            self.audit.log("trigger_done", id=t["id"], name=t["name"])

    # ---- polled conditions
    def poll(self, sample: dict | None) -> None:
        now = time.time()
        procs = None
        for t in self.list():
            if not t["enabled"]:
                continue
            p, st = t["params"], self._state.setdefault(t["id"], {})
            k = t["kind"]
            if k == "cpu_below" and sample:
                if sample["cpu"] < float(p.get("pct", 30)):
                    st.setdefault("since", now)
                    if now - st["since"] >= float(p.get("secs", 30)):
                        self._fire(t, f"cpu back to {sample['cpu']:.0f}%")
                else:
                    st.pop("since", None)
            elif k == "battery_above" and sample and sample.get("battery"):
                b = sample["battery"]
                if b["percent"] >= float(p.get("pct", 100)) and not __import__("pacman_ai.computer.sysinfo", fromlist=["on_battery"]).on_battery(b):
                    self._fire(t, f"battery at {b['percent']}%")
            elif k == "user_returns":
                # blueprint 484 (opt-in: the user creates this routine): away for at least away_min minutes, then back at the
                # keyboard/mouse. Local input timing only - no camera, no microphone.
                idle = self.idle()
                if idle is not None:
                    if idle >= float(p.get("away_min", 10)) * 60:
                        st["away"] = True
                    elif st.get("away") and idle < 60:
                        st["away"] = False
                        self._fire(t, "you're back at your PC")
            elif k == "file_exists":
                path = _expand(p.get("path", ""))
                if path and os.path.exists(path):
                    self._fire(t, f"{path} is there")
            elif k == "process_stopped":
                # fires only after the app was SEEN running, then gone (a name that never ran can't "close")
                want = str(p.get("name", "")).lower()
                if procs is None:
                    procs = self.processes()                   # one tasklist per poll, however many watches
                alive = any(fnmatch.fnmatch(n, want) or n == want or n == want + ".exe" for n in procs) if procs else None
                if alive:
                    st["seen"] = True
                elif alive is False and st.get("seen"):
                    self._fire(t, f"{p.get('name')} closed")
            elif k in ("cpu_above", "mem_above", "disk_above") and sample:
                value = {"cpu_above": sample["cpu"], "mem_above": sample["mem_pct"], "disk_above": sample["disk_pct"]}[k]
                if value > float(p.get("pct", 90)):
                    st.setdefault("since", now)
                    if now - st["since"] >= float(p.get("secs", 0)):
                        self._fire(t, f"{k.split('_')[0]} at {value:.0f}%")
                else:
                    st.pop("since", None)
            elif k == "battery_below" and sample and sample.get("battery"):
                b = sample["battery"]
                if b["percent"] < float(p.get("pct", 20)) and __import__("pacman_ai.computer.sysinfo", fromlist=["on_battery"]).on_battery(b):
                    self._fire(t, f"battery at {b['percent']}%")
            elif k == "file_changed":
                path = _expand(p.get("path", ""))
                try:
                    mt = max([os.stat(path).st_mtime] + ([os.stat(os.path.join(path, e)).st_mtime for e in os.listdir(path)] if os.path.isdir(path) else []))
                except OSError:
                    mt = None
                if "mtime" in st and mt != st["mtime"]:
                    self._fire(t, f"{path} changed")
                st["mtime"] = mt

    # ---- event-based conditions
    def _on_event(self, ev: dict) -> None:
        kind = ev.get("kind")
        if kind not in ("process_started", "alert"):
            return
        for t in self.list():
            if not t["enabled"]:
                continue
            p = t["params"]
            if t["kind"] == "process_started" and kind == "process_started":
                if fnmatch.fnmatch(ev.get("name", "").lower(), p.get("name", "*").lower()):
                    self._fire(t, f"process {ev.get('name')} started")
            elif t["kind"] == "alert" and kind == "alert":
                if SEV.get(ev.get("sev"), 0) >= SEV.get(p.get("sev", "high"), 3):
                    self._fire(t, f"{ev.get('sev')} alert: {ev.get('message')}")
