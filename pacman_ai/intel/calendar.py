"""Calendar: reads your calendars from standard .ics feeds (Google Calendar, Outlook, Apple, school/Canvas calendars all offer a
private 'iCal/ICS' link) or local .ics files. READ-ONLY. Shows today's events in the briefing and warns you before an event starts.

Add one:  pacman-ai calendar add school "https://....ics"   (the link is a secret, so it is stored in the encrypted vault)
Handles all-day events, UTC / local / named time zones, and the common repeat rules (daily/weekly/monthly/yearly, interval, count, until,
by-day, exceptions). Event text comes from the outside world, so it is treated as untrusted data.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time
import urllib.request
from pathlib import Path

from ..computer import web
from ..util import short
from ..paths import expand as _expand

try:
    from zoneinfo import ZoneInfo
except ImportError:                                   # pragma: no cover
    ZoneInfo = None

_DOW = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
MAX_OCC = 400


def unfold(text: str) -> list[str]:
    out: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def _unescape(v: str) -> str:
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v)


def parse_dt(value: str, params: dict) -> tuple[float, bool]:
    """Returns (epoch, all_day)."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        d = dt.datetime.strptime(value[:8], "%Y%m%d")
        return d.timestamp(), True                      # local midnight
    if value.endswith("Z"):
        return dt.datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc).timestamp(), False
    naive = dt.datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    tzid = params.get("TZID")
    if tzid and ZoneInfo:
        try:
            return naive.replace(tzinfo=ZoneInfo(tzid)).timestamp(), False
        except Exception:
            pass
    return naive.timestamp(), False                     # floating / unknown zone -> local time


def _props(line: str) -> tuple[str, dict, str]:
    head, _, value = line.partition(":")
    name, *rest = head.split(";")
    params = {}
    for r in rest:
        k, _, v = r.partition("=")
        params[k.upper()] = v.strip('"')
    return name.upper(), params, value


def parse_ics(text: str) -> list[dict]:
    events, cur = [], None
    for line in unfold(text):
        if line.startswith("BEGIN:VEVENT"):
            cur = {"exdates": []}
        elif line.startswith("END:VEVENT") and cur is not None:
            if "start" in cur:
                cur.setdefault("end", cur["start"] + (86400 if cur.get("allday") else 3600))
                cur.setdefault("summary", "(no title)")
                events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            name, params, value = _props(line)
            try:
                if name == "DTSTART":
                    cur["start"], cur["allday"] = parse_dt(value, params)
                elif name == "DTEND":
                    cur["end"], _ = parse_dt(value, params)
                elif name == "SUMMARY":
                    cur["summary"] = short(_unescape(value), 120)
                elif name == "LOCATION":
                    cur["location"] = short(_unescape(value), 80)
                elif name == "DESCRIPTION":
                    cur["description"] = short(_unescape(value), 600)
                elif name in ("ATTENDEE", "ORGANIZER"):
                    who = params.get("CN") or value.split(":", 1)[-1].split("@")[0]       # display name, else the mailbox name
                    if who:
                        if name == "ORGANIZER":
                            cur["organizer"] = short(who, 60)
                        elif len(cur.setdefault("attendees", [])) < 20:
                            cur["attendees"].append(short(who, 60))
                elif name == "UID":
                    cur["uid"] = value
                elif name == "RRULE":
                    cur["rrule"] = dict(p.split("=", 1) for p in value.split(";") if "=" in p)
                elif name == "EXDATE":
                    for v in value.split(","):
                        cur["exdates"].append(parse_dt(v, params)[0])
            except ValueError:
                continue
    return events


def expand(ev: dict, lo: float, hi: float) -> list[dict]:
    """Occurrences of one event that overlap [lo, hi)."""
    dur = ev["end"] - ev["start"]
    rule = ev.get("rrule")
    starts = []
    if not rule:
        starts = [ev["start"]]
    else:
        freq = rule.get("FREQ", "")
        interval = max(1, int(rule.get("INTERVAL", 1)))
        count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
        until = None
        if rule.get("UNTIL"):
            try:
                until = parse_dt(rule["UNTIL"], {})[0] + (86400 if len(rule["UNTIL"]) == 8 else 0)
            except ValueError:
                until = None
        base = dt.datetime.fromtimestamp(ev["start"])
        byday = [(_DOW[d[-2:]]) for d in rule.get("BYDAY", "").split(",") if d[-2:] in _DOW]
        n = 0
        cur = base
        for _ in range(MAX_OCC * 4):
            cands = [cur]
            if freq == "WEEKLY" and byday:
                monday = cur - dt.timedelta(days=cur.weekday())
                cands = [monday.replace(hour=base.hour, minute=base.minute, second=base.second) + dt.timedelta(days=d) for d in sorted(byday)]
            for c in cands:
                if c < base:
                    continue
                ts = c.timestamp()
                if until is not None and ts > until:
                    n = None
                    break
                n += 1
                if count is not None and n > count:
                    n = None
                    break
                starts.append(ts)
            if n is None or cur.timestamp() > hi:
                break
            if freq == "DAILY":
                cur += dt.timedelta(days=interval)
            elif freq == "WEEKLY":
                cur += dt.timedelta(weeks=interval)
            elif freq == "MONTHLY":
                m = cur.month - 1 + interval
                try:
                    cur = cur.replace(year=cur.year + m // 12, month=m % 12 + 1)
                except ValueError:                       # e.g. the 31st in a short month: skip that month
                    cur = cur.replace(year=cur.year + m // 12, month=m % 12 + 1, day=28)
            elif freq == "YEARLY":
                try:
                    cur = cur.replace(year=cur.year + interval)
                except ValueError:
                    cur = cur.replace(year=cur.year + interval, day=28)
            else:
                break
    out = []
    for s in starts:
        if any(abs(s - x) < 60 for x in ev["exdates"]):
            continue
        if s + dur > lo and s < hi:
            out.append({**{k: v for k, v in ev.items() if k not in ("rrule", "exdates")}, "start": s, "end": s + dur})
    return out


class Calendar:
    def __init__(self, cfg, vault, db, notifier=None):
        self.cfg, self.vault, self.db, self.notifier = cfg, vault, db, notifier
        self._cache: tuple[float, list[dict]] | None = None
        db.script("CREATE TABLE IF NOT EXISTS cal_alerted(key TEXT PRIMARY KEY, ts REAL);")
        # connected Google/Outlook calendars (set by the app): fetch(lo, hi) -> events, active() -> bool. Cached for 10 minutes
        # over a [yesterday, +8 days] window, so the 2-minute alert job doesn't call the provider every time.
        self.remote_fetch = None
        self.remote_active = lambda: False
        self._rcache: tuple[float, float, float, list[dict]] | None = None

    def sources(self) -> list[dict]:
        return list(self.cfg.get("calendar.sources", []) or [])

    def configured(self) -> bool:
        return bool(self.sources()) or self._remote_on()

    def _remote_on(self) -> bool:
        try:
            return bool(self.remote_fetch and self.remote_active())
        except Exception:  # noqa: BLE001
            return False

    def _remote(self, lo: float, hi: float, refresh: bool) -> list[dict]:
        if not self._remote_on():
            return []
        now = time.time()
        c = self._rcache
        if c and not refresh and now - c[0] < 600 and c[1] <= lo and hi <= c[2]:
            evs = c[3]
        else:
            a, b = (min(lo, now - 86400), max(hi, now + 8 * 86400)) if hi - lo <= 9 * 86400 else (lo, hi)
            try:
                evs = self.remote_fetch(a, b)
            except Exception as e:  # noqa: BLE001 - one broken account must not hide the others
                self.errors = list(self.errors) + [f"connected calendar: {e}"]
                return []
            self._rcache = (now, a, b, evs)
        return [e for e in evs if e["end"] > lo and e["start"] < hi]

    def add_source(self, name: str, url_or_path: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", name):
            raise ValueError("name must be letters, digits, - or _")
        p = _expand(url_or_path)
        srcs = [s for s in self.sources() if s["name"] != name]
        if os.path.isfile(p):
            srcs.append({"name": name, "path": p})
        elif url_or_path.startswith("https://") or url_or_path.startswith("webcal://"):
            if self.vault is None or self.vault.locked:
                raise RuntimeError("the vault is locked - calendar links are secrets and are stored there")
            self.vault.set(f"ics_{name}", url_or_path.replace("webcal://", "https://", 1))
            srcs.append({"name": name, "vault": f"ics_{name}"})
        else:
            raise ValueError("give an https:// (or webcal://) calendar link, or the path of an .ics file")
        self.cfg.set("calendar.sources", srcs)
        self._cache = None
        return f"calendar '{name}' added"

    def _load(self, src: dict) -> str:
        if src.get("path"):
            return Path(src["path"]).read_text(errors="replace", encoding="utf-8")
        url = self.vault.get(src["vault"]) if (self.vault is not None and not self.vault.locked) else None
        if not url:
            raise RuntimeError(f"calendar '{src['name']}': vault is locked or the link is missing")
        web.check_url(url, allow_private=bool(self.cfg.get("calendar.allow_private", False)))
        req = urllib.request.Request(url, headers={"User-Agent": "pacman-ai"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(5_000_000).decode("utf-8", "replace")

    def events(self, lo: float, hi: float, refresh: bool = False) -> list[dict]:
        if not self._cache or refresh or time.time() - self._cache[0] > 900:
            allev, errors = [], []
            for s in self.sources():
                try:
                    for e in parse_ics(self._load(s)):
                        e["calendar"] = s["name"]
                        allev.append(e)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{s['name']}: {e}")
            self._cache = (time.time(), allev)
            self.errors = errors
        out = []
        for e in self._cache[1]:
            out += expand(e, lo, hi)
        out += self._remote(lo, hi, refresh)
        return sorted(out, key=lambda e: e["start"])

    errors: list[str] = []

    @staticmethod
    def fmt(e: dict, now: float | None = None) -> str:
        t = "all day" if e.get("allday") else time.strftime("%I:%M %p", time.localtime(e["start"])).lstrip("0")
        loc = f" @ {e['location']}" if e.get("location") else ""
        return f"{t}  {e['summary']}{loc}"

    def today(self) -> str:
        if not self.configured():
            return "No calendar connected. Add one:  pacman-ai calendar add <name> <https ics link or file>"
        n = dt.datetime.now()
        lo = n.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        evs = [e for e in self.events(lo, lo + 86400) if not (e["end"] <= time.time() and not e.get("allday"))]
        return "\n".join(self.fmt(e) for e in evs) or "Nothing else on your calendar today." + (f"  (errors: {'; '.join(self.errors)})" if self.errors else "")

    def upcoming(self, days: int = 7) -> str:
        if not self.configured():
            return self.today()
        now = time.time()
        evs = self.events(now, now + max(1, min(days, 60)) * 86400)
        lines, last = [], None
        for e in evs[:40]:
            day = time.strftime("%a %b %d", time.localtime(e["start"]))
            if day != last:
                lines.append(day + ":")
                last = day
            lines.append("  " + self.fmt(e))
        return "\n".join(lines) or "Nothing coming up."

    def briefing_line(self) -> str:
        if not self.configured():
            return ""
        try:
            n = dt.datetime.now()
            lo = n.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            todays = [e for e in self.events(lo, lo + 86400) if e["end"] > time.time() or e.get("allday")]
        except Exception:
            return ""
        if not todays:
            return "Your calendar is clear for the rest of today."
        nxt = next((e for e in todays if not e.get("allday") and e["start"] > time.time()), todays[0])
        when = "" if nxt.get("allday") else " at " + time.strftime("%I:%M %p", time.localtime(nxt["start"])).lstrip("0")
        return f"You have {len(todays)} event{'s' if len(todays) != 1 else ''} today; next is {nxt['summary']}{when}."

    def due_alerts(self, minutes: float | None = None) -> list[dict]:
        """Events starting within `minutes` that we have not warned about yet (each occurrence is warned once)."""
        if not self.configured():
            return []
        minutes = float(minutes if minutes is not None else self.cfg.get("calendar.alert_minutes", 15))
        now = time.time()
        out = []
        for e in self.events(now, now + minutes * 60):
            if e.get("allday") or e["start"] < now - 60:
                continue
            key = f"{e.get('uid', e['summary'])}@{int(e['start'])}"
            if self.db.one("SELECT 1 FROM cal_alerted WHERE key=?", (key,)):
                continue
            self.db.run("INSERT INTO cal_alerted(key, ts) VALUES(?,?)", (key, now))
            out.append(e)
        self.db.run("DELETE FROM cal_alerted WHERE ts<?", (now - 7 * 86400,))
        return out
