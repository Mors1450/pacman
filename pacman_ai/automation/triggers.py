"""Event triggers: "when X happens, do Y". Conditions are checked continuously by the automation engine.

kinds   cpu_above{pct,secs} | mem_above{pct} | disk_above{pct} | battery_below{pct} | file_changed{path}
        process_started{name} | process_stopped{name} | alert{sev}
actions notify | prompt (Pakman handles it in the background) | command
"""
from __future__ import annotations

import fnmatch
import json
import os
import time

KINDS = {"cpu_above", "mem_above", "disk_above", "battery_below", "file_changed", "process_started", "process_stopped", "alert"}
ACTIONS = {"notify", "prompt", "command"}
SEV = {"info": 0, "low": 1, "medium": 2, "high": 3}


class TriggerEngine:
    def __init__(self, db, bus, audit, dispatch=None):
        self.db, self.bus, self.audit, self.dispatch = db, bus, audit, dispatch
        db.script("""CREATE TABLE IF NOT EXISTS triggers(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, params TEXT,
            action TEXT, payload TEXT, cooldown REAL DEFAULT 300, last_fired REAL DEFAULT 0, enabled INTEGER DEFAULT 1, fired INTEGER DEFAULT 0);""")
        self._state: dict[int, dict] = {}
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

    # ---- polled conditions
    def poll(self, sample: dict | None) -> None:
        now = time.time()
        for t in self.list():
            if not t["enabled"]:
                continue
            p, st = t["params"], self._state.setdefault(t["id"], {})
            k = t["kind"]
            if k in ("cpu_above", "mem_above", "disk_above") and sample:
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
                path = os.path.expanduser(p.get("path", ""))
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
