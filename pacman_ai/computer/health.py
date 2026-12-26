"""Predictive PC health: samples a few numbers every half hour and looks for slow trends a human would miss.

 * disk-full prediction     linear fit of used space over time -> "full in about N days"
 * memory-leak detection    a process whose memory only ever grows (fit quality + size + duration thresholds)
 * battery wear             full-charge capacity vs design capacity, plus cycle count
 * temperature creep        average temperature this week vs last

Everything is local and read-only (Windows process list + working sets, battery WMI classes, drive usage) and uses the shared SQLite database. The maths lives in pure functions
that take lists of numbers, so they are fully testable without waiting weeks for real data."""
from __future__ import annotations

import os
import shutil
import time

from ..util import human_bytes

DAY = 86400.0


# ----------------------------------------------------------------------------- pure maths
def linfit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    """Least squares y = a + b*x. Returns (slope b, intercept a, r2). r2 is 0 when y is constant."""
    n = len(xs)
    if n < 2:
        return 0.0, ys[0] if ys else 0.0, 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, my, 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    b = sxy / sxx
    a = my - b * mx
    sst = sum((y - my) ** 2 for y in ys)
    if sst == 0:
        return b, a, 0.0
    sse = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
    return b, a, max(0.0, 1 - sse / sst)


def predict_disk(rows: list[tuple[float, float, float]], now: float | None = None, window_days: float = 21) -> dict:
    """rows = [(ts, used_bytes, total_bytes)]. Returns {'status', 'days_left', 'per_day', 'confidence', 'text'}."""
    now = now or time.time()
    rows = sorted(r for r in rows if now - r[0] <= window_days * DAY)
    if len(rows) < 6 or rows[-1][0] - rows[0][0] < 1.0 * DAY:
        return {"status": "learning", "text": "Still learning your disk habits (needs about a day of samples)."}
    ts0 = rows[0][0]
    xs = [(t - ts0) / DAY for t, _, _ in rows]
    ys = [u for _, u, _ in rows]
    slope, _, r2 = linfit(xs, ys)
    total, used = rows[-1][2], rows[-1][1]
    free = max(0.0, total - used)
    if slope <= 0 or slope < total * 0.0001:                # growing slower than 0.01% of the disk per day = flat
        return {"status": "stable", "per_day": max(slope, 0.0), "days_left": None, "confidence": r2,
                "text": f"Disk use is stable ({human_bytes(free)} free)."}
    days = free / slope
    conf = "high" if r2 >= 0.85 else "medium" if r2 >= 0.5 else "low"
    when = time.strftime("%b %d", time.localtime(now + days * DAY)) if days < 3650 else "not in the foreseeable future"
    sev = "critical" if days < 7 else "warning" if days < 30 else "ok"
    return {"status": sev, "per_day": slope, "days_left": days, "confidence": r2,
            "text": f"Disk is growing about {human_bytes(slope)}/day; at that rate the remaining {human_bytes(free)} lasts about "
                    f"{days:.0f} days (around {when}). Confidence: {conf}."}


def detect_leaks(series: dict[str, list[tuple[float, float]]], min_hours: float = 3.0, min_growth: float = 150 * 1024 * 1024,
                 min_samples: int = 6) -> list[dict]:
    """series = {process name: [(ts, rss_bytes)]}. A leak = steady growth: good linear fit, big total growth, long enough,
    and almost never shrinking. Returns the suspects sorted by growth rate."""
    out = []
    for name, pts in series.items():
        pts = sorted(pts)
        if len(pts) < min_samples or pts[-1][0] - pts[0][0] < min_hours * 3600:
            continue
        xs = [(t - pts[0][0]) / 3600 for t, _ in pts]
        ys = [v for _, v in pts]
        slope, _, r2 = linfit(xs, ys)
        growth = ys[-1] - ys[0]
        drops = sum(1 for a, b in zip(ys, ys[1:]) if b < a * 0.97)
        if slope > 0 and r2 >= 0.8 and growth >= min_growth and drops <= max(1, len(ys) // 10):
            out.append({"name": name, "per_hour": slope, "growth": growth, "now": ys[-1], "r2": r2,
                        "hours": xs[-1]})
    out.sort(key=lambda d: -d["per_hour"])
    return out


def battery_health(energy_full: float, energy_design: float, cycles: int | None = None) -> dict:
    if not energy_design or energy_design <= 0:
        return {"status": "unknown", "text": "No battery capacity data."}
    pct = 100.0 * energy_full / energy_design
    pct = min(pct, 100.0)
    status = "good" if pct >= 85 else "worn" if pct >= 70 else "poor" if pct >= 50 else "replace"
    cyc = f", {cycles} charge cycles" if cycles else ""
    advice = {"good": "Battery is healthy.", "worn": "Normal wear; no action needed.",
              "poor": "Noticeably worn: expect shorter runtime.", "replace": "Battery holds under half its original charge; consider replacing it."}[status]
    return {"status": status, "percent": round(pct, 1), "cycles": cycles,
            "text": f"Battery holds {pct:.0f}% of its original capacity{cyc}. {advice}"}


def temp_creep(rows: list[tuple[float, float]], now: float | None = None) -> dict | None:
    now = now or time.time()
    this = [t for ts, t in rows if now - ts <= 7 * DAY and t]
    prev = [t for ts, t in rows if 7 * DAY < now - ts <= 14 * DAY and t]
    if len(this) < 20 or len(prev) < 20:
        return None
    d = sum(this) / len(this) - sum(prev) / len(prev)
    if d >= 5:
        return {"delta": d, "text": f"Average temperature is {d:.0f}C higher than last week. Dust in the fans or dried-out thermal paste are common causes."}
    return None


# ----------------------------------------------------------------------------- live readers
BATTERY_PS = r"""
$full = @(Get-CimInstance -Namespace root/wmi -ClassName BatteryFullChargedCapacity -ErrorAction SilentlyContinue)
$static = @(Get-CimInstance -Namespace root/wmi -ClassName BatteryStaticData -ErrorAction SilentlyContinue)
$cycles = @(Get-CimInstance -Namespace root/wmi -ClassName BatteryCycleCount -ErrorAction SilentlyContinue)
@{ full = @($full | ForEach-Object { [double]$_.FullChargedCapacity });
   design = @($static | ForEach-Object { [double]$_.DesignedCapacity });
   cycles = @($cycles | ForEach-Object { [int]$_.CycleCount }) } | ConvertTo-Json -Compress
"""


def parse_battery_capacity(d) -> tuple[float, float, int | None] | None:
    """Windows WMI battery numbers (mWh) -> (full, design, cycles). Several batteries are summed; missing data -> None."""
    if not isinstance(d, dict):
        return None
    def nums(k):
        v = d.get(k)
        return [float(x) for x in (v if isinstance(v, list) else [v]) if isinstance(x, (int, float)) and x > 0]
    full, design = sum(nums("full")), sum(nums("design"))
    if not full or not design:
        return None
    cyc = nums("cycles")
    return full, design, int(max(cyc)) if cyc else None


def read_battery_capacity(runner=None) -> tuple[float, float, int | None] | None:
    """Full-charge vs design capacity from Windows (root/wmi). None on desktops or when Windows doesn't expose it."""
    try:
        from ..winapp import winps
        return parse_battery_capacity(winps.run_json(BATTERY_PS, timeout=20, runner=runner))
    except (RuntimeError, OSError, ImportError, ValueError):
        return None


def top_processes(n: int = 12) -> dict[str, float]:
    """Working-set bytes summed by process name (Windows process list), biggest n."""
    from ..security import monitor_win
    agg: dict[str, float] = {}
    try:
        procs, _ticks, _now = monitor_win.snapshot({}, 0)
    except Exception:  # noqa: BLE001 - a health sample must never break the scheduler
        return {}
    for p in procs:
        if p.get("rss"):
            agg[p["name"]] = agg.get(p["name"], 0) + p["rss"]
    return dict(sorted(agg.items(), key=lambda kv: -kv[1])[:n])


class Health:
    def __init__(self, db, sampler=None):
        self.db = db
        db.script("""
        CREATE TABLE IF NOT EXISTS health_samples(ts REAL, disk_used REAL, disk_total REAL, mem_pct REAL, temp REAL, bat_pct REAL);
        CREATE INDEX IF NOT EXISTS health_ts ON health_samples(ts);
        CREATE TABLE IF NOT EXISTS health_procs(ts REAL, name TEXT, rss REAL);
        CREATE INDEX IF NOT EXISTS health_procs_ts ON health_procs(ts);
        CREATE TABLE IF NOT EXISTS health_battery(ts REAL, full REAL, design REAL, cycles INTEGER);
        """)

    def record(self, now: float | None = None, procs: dict | None = None, sample: dict | None = None) -> None:
        now = now or time.time()
        if sample is None:
            from .sysinfo import meminfo, temperature, battery, system_drive
            du = shutil.disk_usage(system_drive())
            m = meminfo()
            mt = m.get("MemTotal", 1)
            b = battery()
            sample = {"disk_used": du.used, "disk_total": du.total, "mem_pct": 100.0 * (mt - m.get("MemAvailable", 0)) / mt,
                      "temp": temperature(), "bat_pct": b["percent"] if b else None}
        self.db.run("INSERT INTO health_samples VALUES (?,?,?,?,?,?)",
                    (now, sample["disk_used"], sample["disk_total"], sample.get("mem_pct"), sample.get("temp"), sample.get("bat_pct")))
        for name, rss in (procs if procs is not None else top_processes()).items():
            self.db.run("INSERT INTO health_procs VALUES (?,?,?)", (now, name, rss))
        if procs is None and sample.get("bat_pct") is not None:              # laptops only, once a day (it starts PowerShell)
            last = self.db.one("SELECT ts FROM health_battery ORDER BY ts DESC LIMIT 1")
            if not last or now - last["ts"] > DAY:
                bc = read_battery_capacity()
                if bc:
                    self.db.run("INSERT INTO health_battery VALUES (?,?,?,?)", (now, bc[0], bc[1], bc[2]))
        cutoff = now - 60 * DAY                                 # keep two months
        self.db.run("DELETE FROM health_samples WHERE ts<?", (cutoff,))
        self.db.run("DELETE FROM health_procs WHERE ts<?", (cutoff,))

    # ---- analysis
    def disk(self, now: float | None = None) -> dict:
        rows = [(r["ts"], r["disk_used"], r["disk_total"]) for r in self.db.query("SELECT ts,disk_used,disk_total FROM health_samples ORDER BY ts")]
        return predict_disk(rows, now)

    def leaks(self) -> list[dict]:
        series: dict[str, list] = {}
        for r in self.db.query("SELECT ts,name,rss FROM health_procs WHERE ts>? ORDER BY ts", (time.time() - 3 * DAY,)):
            series.setdefault(r["name"], []).append((r["ts"], r["rss"]))
        return detect_leaks(series)

    def battery(self) -> dict:
        row = self.db.one("SELECT * FROM health_battery ORDER BY ts DESC LIMIT 1")
        if row:
            return battery_health(row["full"], row["design"], row["cycles"])
        live = read_battery_capacity()
        return battery_health(*live) if live else {"status": "none", "text": "No battery capacity reported by Windows (desktop PC, or the battery driver doesn't expose it)."}

    def warnings(self) -> list[tuple[str, str]]:
        """(key, message) for the proactive nudger: only real problems."""
        out = []
        d = self.disk()
        if d.get("status") in ("critical", "warning"):
            out.append(("health_disk", d["text"] + " Say 'what can I clean up' to free space."))
        for L in self.leaks()[:2]:
            out.append((f"health_leak_{L['name']}", f"{L['name']} has grown by {human_bytes(L['growth'])} over {L['hours']:.0f}h and never shrinks: "
                                                    f"it looks like a memory leak. Restarting it would free {human_bytes(L['now'])}."))
        b = self.battery()
        if b.get("status") in ("poor", "replace"):
            out.append(("health_battery", b["text"]))
        rows = [(r["ts"], r["temp"]) for r in self.db.query("SELECT ts,temp FROM health_samples WHERE ts>?", (time.time() - 15 * DAY,))]
        tc = temp_creep(rows)
        if tc:
            out.append(("health_temp", tc["text"]))
        return out

    def report(self) -> str:
        n = self.db.one("SELECT COUNT(*) c FROM health_samples")["c"]
        lines = ["PC HEALTH FORECAST", ""]
        lines.append("Disk: " + self.disk()["text"])
        lk = self.leaks()
        lines.append("Memory leaks: " + ("; ".join(f"{L['name']} +{human_bytes(L['per_hour'])}/h (now {human_bytes(L['now'])})" for L in lk)
                                         if lk else "none detected."))
        lines.append("Battery: " + self.battery()["text"])
        rows = [(r["ts"], r["temp"]) for r in self.db.query("SELECT ts,temp FROM health_samples WHERE ts>?", (time.time() - 15 * DAY,))]
        tc = temp_creep(rows)
        lines.append("Temperature: " + (tc["text"] if tc else "no worrying trend."))
        lines += ["", f"({n} samples so far; predictions get sharper over days. Sampled every 30 minutes, kept 60 days, never leaves this PC.)"]
        return "\n".join(lines)
