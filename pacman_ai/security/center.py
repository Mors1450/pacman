"""Security center: the background watchdog. One thread continuously samples system, process and network state,
runs periodic file/integrity scans, raises de-duplicated alerts and keeps the live 'security status'."""
from __future__ import annotations

import threading
import re
import time

from ..computer.sysinfo import SystemSampler
from ..util import try_lock
from .monitor import NetworkMonitor, ProcessMonitor

SEV_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3}


class SecurityCenter:
    def __init__(self, cfg, db, bus, audit, guardian, filescanner, notify=None, vault=None, sandbox=None):
        self.cfg, self.db, self.bus, self.audit, self.guardian = cfg, db, bus, audit, guardian
        self.files, self.notify, self.vault, self.sandbox = filescanner, notify, vault, sandbox
        db.script("""CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, ts REAL, sev TEXT, source TEXT,
                     message TEXT, key TEXT, acked INTEGER DEFAULT 0);""")
        self.sampler, self.procs, self.net = SystemSampler(), ProcessMonitor(), NetworkMonitor()
        self.last_sample: dict = {}
        self.last_procs: list[dict] = []
        self.last_net: dict = {}
        self.last_file_scan = self.last_integrity = 0.0
        self._last_alert: dict[str, float] = {}
        try:
            self.collapse_duplicates()                       # clean up the duplicate flood older versions left behind
        except Exception:  # noqa: BLE001
            pass
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy_since: float | None = None
        self._tick_n = 0
        self._scan_lock = threading.Lock()
        self.owner = True
        self._owner_lock = None

    # ---------------------------------------------------------------- alerts
    def raise_alert(self, sev: str, source: str, message: str, key: str | None = None) -> int | None:
        if not self.owner:                                    # another Pakman process (the daemon) raises alerts
            return None
        key = key or f"{source}:{message}"
        cooldown = float(self.cfg.get("security.alert_cooldown", 300))
        now = time.time()
        if now - self._last_alert.get(key, 0) < cooldown:
            return None
        self._last_alert[key] = now
        # The same finding again (a scan re-runs every few minutes) is ONE alert, not a new row each time: that is how a PC
        # ended up with 2104 "open" medium alerts. Still open -> refresh it quietly. You dismissed it this week -> stay quiet.
        prev = self.db.one("SELECT id, acked, ts, sev FROM alerts WHERE key=? ORDER BY id DESC LIMIT 1", (key,))
        if prev:
            if not prev["acked"]:
                if SEV_RANK.get(sev, 0) > SEV_RANK.get(prev["sev"], 0):
                    self.db.run("UPDATE alerts SET ts=?, sev=?, message=? WHERE id=?", (now, sev, message, prev["id"]))
                else:
                    self.db.run("UPDATE alerts SET ts=? WHERE id=?", (now, prev["id"]))
                return None
            if now - float(prev["ts"] or 0) < 7 * 86400 and SEV_RANK.get(sev, 0) <= SEV_RANK.get(prev["sev"], 0):
                return None
        aid = self.db.run("INSERT INTO alerts(ts,sev,source,message,key) VALUES (?,?,?,?,?)", (now, sev, source, message, key))
        self.audit.log("alert", sev=sev, source=source, message=message[:300])
        self.bus.publish("alert", id=aid, sev=sev, source=source, message=message)
        min_sev = self.cfg.get("security.notify_min_severity", "high")
        if self.notify and SEV_RANK.get(sev, 0) >= SEV_RANK.get(min_sev, 3):
            try:
                self.notify(f"Pakman security: {sev.upper()}", message[:160])
            except Exception:
                pass
        return aid

    def collapse_duplicates(self) -> int:
        """Old versions stored the same finding again every scan. Keep the newest open one per key; mark the rest as dismissed."""
        return self.db.run("UPDATE alerts SET acked=1 WHERE acked=0 AND key IS NOT NULL AND id NOT IN "
                           "(SELECT MAX(id) FROM alerts WHERE acked=0 AND key IS NOT NULL GROUP BY key)")

    def alerts(self, unacked_only: bool = True, n: int = 50) -> list[dict]:
        sql = "SELECT * FROM alerts " + ("WHERE acked=0 " if unacked_only else "") + "ORDER BY ts DESC LIMIT ?"
        return self.db.query(sql, (n,))

    def ack(self, alert_id: int | None = None) -> int:
        if alert_id is None:
            return self.db.run("UPDATE alerts SET acked=1 WHERE acked=0")
        return self.db.run("UPDATE alerts SET acked=1 WHERE id=?", (alert_id,))

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        recent = self.db.query("SELECT sev, COUNT(*) AS n FROM alerts WHERE acked=0 AND ts>? GROUP BY sev", (time.time() - 86400,))
        counts = {r["sev"]: r["n"] for r in recent}
        if self.guardian.estopped:
            level = "ESTOP"
        elif counts.get("high"):
            level = "RED"
        elif counts.get("medium"):
            level = "YELLOW"
        else:
            level = "GREEN"
        try:
            audit_ok = self.audit.verify()[0]
        except OSError:
            audit_ok = False
        return {"level": level, "alerts": counts, "estop": self.guardian.estopped, "audit_ok": audit_ok,
                "sandbox": self.sandbox.mode if self.sandbox else "n/a",
                "vault": ("n/a" if not self.vault or not self.vault.exists() else ("locked" if self.vault.locked else "unlocked")),
                "processes": len(self.last_procs), "listeners": len(self.last_net.get("listeners", [])),
                "last_file_scan": self.last_file_scan, "last_integrity": self.last_integrity}

    # ---------------------------------------------------------------- loop
    def tick(self) -> None:
        self._tick_n += 1
        s = self.sampler.sample()
        self.last_sample = s
        if s["mem_pct"] > 95:
            self.raise_alert("medium", "system", f"memory usage is {s['mem_pct']:.0f}%", "sys:mem")
        if s["disk_pct"] > 95:
            self.raise_alert("medium", "system", f"root disk is {s['disk_pct']:.0f}% full", "sys:disk")
        if s["temp"] and s["temp"] > 90:
            self.raise_alert("medium", "system", f"temperature is {s['temp']:.0f}°C", "sys:temp")
        procs, new, findings = self.procs.scan()
        self.last_procs = procs
        for fd in findings:
            self.raise_alert(fd["sev"], "process", f"{fd['name']} (pid {fd['pid']}, {fd['user']}): {fd['reason']}", f"proc:{fd['name']}:{re.sub(r'[0-9]+', '#', fd['reason'])}")
        for p in new:
            self.bus.publish("process_started", pid=p["pid"], name=p["name"], cmd=p["cmd"][:120])
        if self._tick_n % 3 == 0:
            self.last_net = self.net.check()
            for fd in self.last_net["findings"]:
                self.raise_alert(fd["sev"], "network", fd["reason"], f"net:{re.sub(r'[0-9]+', '#', fd['reason'])}")
        now = time.time()
        if now - self.last_file_scan > float(self.cfg.get("security.file_scan_interval", 900)):
            self.run_file_scan(quick=True)
        if now - self.last_integrity > float(self.cfg.get("security.integrity_interval", 3600)):
            self.run_integrity()

    def run_file_scan(self, targets: list[str] | None = None, quick: bool = False) -> list[dict]:
        with self._scan_lock:
            findings = self.files.scan(targets, max_files=15000 if quick else 60000, seconds=25 if quick else 120)
            self.last_file_scan = time.time()
        for f in findings:
            self.raise_alert(f["sev"], "files", f"{f['path']}: {f['reason']}", f"file:{f['path']}:{f['reason']}")
        return findings

    def run_integrity(self) -> list[dict]:
        findings = self.files.integrity_check()
        self.last_integrity = time.time()
        for f in findings:
            self.raise_alert(f["sev"], "integrity", f"{f['path']}: {f['reason']}", f"int:{f['path']}:{f['reason']}")
        return findings

    def _loop(self) -> None:
        interval = float(self.cfg.get("security.monitor_interval", 3))
        while not self._stop.is_set():
            self._busy_since = time.time()                    # the watchdog spots a pass that never ends
            try:
                self.tick()
            except Exception as e:  # the watchdog must never die
                self.raise_alert("low", "pacman", f"monitor error: {type(e).__name__}: {e}", "mon:error")
            self._busy_since = None
            self._stop.wait(interval)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.sampler.sample()                                 # prime the CPU/net deltas
        if self._owner_lock is None:                          # a watchdog restart keeps the lock this process already holds
            self._owner_lock = try_lock("security")
        self.owner = self._owner_lock is not None
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="security-center", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
