"""Routine learning: notices what you do at about the same time on most days, and offers to do it for you.

Privacy: it only records WHAT KIND of thing you did (an app name or a tool category) and WHEN. Never file names, URLs, message
text or anything you typed. It stays in the local database, you can see every habit it learned, delete one, or switch the whole
feature off (`routines.enabled`). It only ever SUGGESTS: it never launches anything by itself."""
from __future__ import annotations

import re
import statistics
import time

DAY = 86400.0
SAFE_KEY = re.compile(r"^[a-z0-9][a-z0-9 ._+-]{0,40}$")


def _kind_of_day(ts: float) -> str:
    return "weekend" if time.localtime(ts).tm_wday >= 5 else "weekday"


def _minute(ts: float) -> int:
    t = time.localtime(ts)
    return t.tm_hour * 60 + t.tm_min


def find_habits(events: list[tuple[float, str, str]], now: float | None = None, window_days: int = 35,
                min_days: int = 4, min_share: float = 0.55, tolerance: int = 50) -> list[dict]:
    """events = [(ts, kind, key)]. A habit = the same action near the same time of day on a big share of weekdays (or weekends).
    Returns [{kind, key, day_type, minute, days, share}] sorted by strength."""
    now = now or time.time()
    events = [e for e in events if now - e[0] <= window_days * DAY]
    if not events:
        return []
    # which calendar days did the user use Pakman at all (so one idle week doesn't count against a habit)
    active: dict[str, set[str]] = {"weekday": set(), "weekend": set()}
    per: dict[tuple[str, str, str], dict[str, list[int]]] = {}
    for ts, kind, key in events:
        d = time.strftime("%Y-%m-%d", time.localtime(ts))
        dt = _kind_of_day(ts)
        active[dt].add(d)
        per.setdefault((kind, key, dt), {}).setdefault(d, []).append(_minute(ts))
    out = []
    for (kind, key, dt), days in per.items():
        observed = len(active[dt])
        if len(days) < min_days or observed < min_days:
            continue
        firsts = [min(v) for v in days.values()]               # first time that day
        med = statistics.median(firsts)
        within = [m for m in firsts if abs(m - med) <= tolerance]
        share = len(within) / observed
        if len(within) >= min_days and share >= min_share:
            out.append({"kind": kind, "key": key, "day_type": dt, "minute": int(statistics.median(within)),
                        "days": len(within), "share": round(share, 2)})
    out.sort(key=lambda h: (-h["share"], -h["days"]))
    return out


def fmt_minute(m: int) -> str:
    h, mm = divmod(m, 60)
    return f"{(h % 12) or 12}:{mm:02d} {'am' if h < 12 else 'pm'}"


class Routines:
    def __init__(self, db, cfg=None):
        self.db, self.cfg = db, cfg
        db.script("""
        CREATE TABLE IF NOT EXISTS routine_events(ts REAL, kind TEXT, key TEXT);
        CREATE INDEX IF NOT EXISTS routine_ts ON routine_events(ts);
        CREATE TABLE IF NOT EXISTS routine_ignore(kind TEXT, key TEXT, PRIMARY KEY(kind,key));
        """)
        self._suggested: dict[str, str] = {}

    def enabled(self) -> bool:
        return not self.cfg or bool(self.cfg.get("routines.enabled", True))

    def note(self, kind: str, key: str, ts: float | None = None) -> bool:
        key = (key or "").strip().lower()
        if not self.enabled() or not SAFE_KEY.match(key) or len(key.split()) > 3 or len(key) > 30:
            return False                                        # silently refuse anything that looks like free text
        self.db.run("INSERT INTO routine_events VALUES (?,?,?)", (ts or time.time(), kind, key))
        self.db.run("DELETE FROM routine_events WHERE ts<?", (time.time() - 60 * DAY,))
        return True

    def habits(self, now: float | None = None) -> list[dict]:
        ignored = {(r["kind"], r["key"]) for r in self.db.query("SELECT * FROM routine_ignore")}
        rows = [(r["ts"], r["kind"], r["key"]) for r in self.db.query("SELECT * FROM routine_events")]
        return [h for h in find_habits(rows, now) if (h["kind"], h["key"]) not in ignored]

    def due(self, now: float | None = None, lead: int = 15, late: int = 45) -> list[dict]:
        """Habits whose usual time is within `lead` minutes ahead or `late` minutes behind, and not yet done today."""
        now = now or time.time()
        dt, nowm, today = _kind_of_day(now), _minute(now), time.strftime("%Y-%m-%d", time.localtime(now))
        start = time.mktime(time.strptime(today, "%Y-%m-%d"))
        done = {(r["kind"], r["key"]) for r in self.db.query("SELECT kind,key FROM routine_events WHERE ts>=?", (start,))}
        out = []
        for h in self.habits(now):
            if h["day_type"] != dt or (h["kind"], h["key"]) in done:
                continue
            if -late <= h["minute"] - nowm <= lead:
                out.append(h)
        return out

    def suggestions(self, now: float | None = None) -> list[tuple[str, str]]:
        today = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
        out = []
        for h in self.due(now):
            k = f"routine_{h['kind']}_{h['key']}"
            if self._suggested.get(k) == today:
                continue
            self._suggested[k] = today
            verb = "open" if h["kind"] == "app" else "run"
            out.append((k, f"You usually {verb} {h['key']} around {fmt_minute(h['minute'])} on {h['day_type']}s. Want me to?"))
        return out

    def ignore(self, key: str) -> int:
        key = key.strip().lower()
        n = 0
        for h in self.habits():
            if h["key"] == key:
                self.db.run("INSERT OR IGNORE INTO routine_ignore VALUES (?,?)", (h["kind"], key))
                n += 1
        self.db.run("DELETE FROM routine_events WHERE key=?", (key,))
        return n

    def clear(self) -> None:
        self.db.run("DELETE FROM routine_events")
        self.db.run("DELETE FROM routine_ignore")

    def report(self) -> str:
        n = self.db.one("SELECT COUNT(*) c FROM routine_events")["c"]
        hs = self.habits()
        if not hs:
            return (f"I haven't spotted a routine yet ({n} actions noted). I need the same thing at about the same time on 4+ "
                    "weekdays or weekends. I only note app names and tool types, never what you type.")
        lines = ["ROUTINES I'VE NOTICED", ""]
        for h in hs[:15]:
            lines.append(f"  {h['key']:<22} ~{fmt_minute(h['minute']):<9} {h['day_type']}s  ({h['days']} days, {int(h['share'] * 100)}% of them)")
        lines += ["", "Say 'forget the routine <name>' to delete one, or set routines.enabled to false to stop learning."]
        return "\n".join(lines)
