"""Natural-language time parsing for reminders and schedules.

Produces a *spec* string understood by the scheduler:
  at:<epoch>        one-off
  every:<seconds>   fixed interval
  daily:HH:MM       every day
  weekly:<0-6>:HH:MM  every week (0 = Monday)
"""
from __future__ import annotations

import datetime as dt
import re
import time
from dataclasses import dataclass

DOW = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_UNIT = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|s|m|h|d|w)"
_TIME = r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?|(?P<word>noon|midnight)"


@dataclass
class Parsed:
    spec: str
    first: float          # epoch of first firing
    label: str            # human description
    rest: str             # leftover text (the reminder message)


def unit_seconds(u: str) -> int:
    u = u.lower()
    if u.startswith("w"):
        return 604800
    if u.startswith("d"):
        return 86400
    if u.startswith("h"):
        return 3600
    if u.startswith("mi") or u == "m":
        return 60
    return 1


def _hm(m: re.Match, now: dt.datetime | None = None) -> tuple[int, int] | None:
    if m.groupdict().get("word") == "noon":
        return 12, 0
    if m.groupdict().get("word") == "midnight":
        return 0, 0
    h, mi = int(m.group("h")), int(m.group("m") or 0)
    ap = (m.group("ap") or "").replace(".", "").lower()
    if mi > 59 or h > 24:
        return None
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap and now is not None and 1 <= h <= 11 and ":" not in (m.group(0) or ""):
        # bare "at 5": choose whichever of 5:00 / 17:00 comes next
        c1 = now.replace(hour=h, minute=mi, second=0, microsecond=0)
        if c1 <= now:
            h += 12
    return h, mi


def _clean_rest(text: str, span: tuple[int, int]) -> str:
    rest = (text[: span[0]] + " " + text[span[1]:]).strip()
    rest = re.sub(r"\s+", " ", rest)
    rest = re.sub(r"^(to|that|about|:|,|-)\s+", "", rest, flags=re.I)
    return rest.strip(" ,.-")


def parse_when(text: str, now_ts: float | None = None) -> Parsed | None:
    now = dt.datetime.fromtimestamp(now_ts or time.time())
    low = text.lower()

    m = re.search(rf"\bevery\s+(\d+)\s*{_UNIT}\b", low)
    if m:
        secs = int(m.group(1)) * unit_seconds(m.group(2))
        return Parsed(f"every:{secs}", now.timestamp() + secs, f"every {m.group(1)} {m.group(2)}", _clean_rest(text, m.span()))

    m = re.search(rf"\bevery\s+(day|morning|evening|night|weekday)(?:\s+at)?\s*(?:{_TIME})?", low)
    if m and (m.group("h") or m.group("word") or True):
        hm = _hm(m) if (m.group("h") or m.group("word")) else None
        defaults = {"morning": (8, 0), "evening": (18, 0), "night": (21, 0)}
        h, mi = hm or defaults.get(m.group(1), (9, 0))
        if hm and m.group(1) in ("evening", "night") and 1 <= h < 12 and not re.search(r"\b(?:a\.?m|p\.?m)\b|\d\s*[ap]m", m.group(0)):
            h += 12                                       # "every night at 10" means 10 pm
        first = now.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
        if first <= now:
            first += dt.timedelta(days=1)
        if m.group(1) == "weekday":
            from .scheduler import next_after
            spec = f"weekdays:{h % 24:02d}:{mi:02d}"
            return Parsed(spec, next_after(spec, now.timestamp() - 1), f"every weekday at {h % 24:02d}:{mi:02d}", _clean_rest(text, m.span()))
        return Parsed(f"daily:{h % 24:02d}:{mi:02d}", first.timestamp(), f"every day at {h % 24:02d}:{mi:02d}", _clean_rest(text, m.span()))

    m = re.search(rf"\bevery\s+(mon|tue|wed|thu|fri|sat|sun)\w*(?:\s+at)?\s*(?:{_TIME})?", low)
    if m:
        d = DOW[m.group(1)]
        hm = _hm(m) if (m.group("h") or m.group("word")) else None
        h, mi = hm or (9, 0)
        first = now.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
        first += dt.timedelta(days=(d - now.weekday()) % 7)
        if first <= now:
            first += dt.timedelta(days=7)
        return Parsed(f"weekly:{d}:{h % 24:02d}:{mi:02d}", first.timestamp(), f"every {m.group(1)} at {h % 24:02d}:{mi:02d}", _clean_rest(text, m.span()))

    m = re.search(rf"\bin\s+(?:(\d+(?:\.\d+)?)|(an?|half an?))\s*{_UNIT}\b", low)
    if m:
        qty = float(m.group(1)) if m.group(1) else (0.5 if (m.group(2) or "").startswith("half") else 1.0)
        secs = int(qty * unit_seconds(m.group(3)))
        return Parsed(f"at:{now.timestamp() + secs:.0f}", now.timestamp() + secs,
                      f"in {m.group(1) or m.group(2)} {m.group(3)}", _clean_rest(text, m.span()))

    # one-off weekday: "friday", "next friday 5pm", "on monday at 9am"
    m = re.search(rf"\b(?:on\s+|next\s+|this\s+)?(?P<dow>monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b"
                  rf"(?:\s+(?:at\s+)?(?:{_TIME}))?", low)
    if m:
        d = DOW[m.group("dow")[:3]]
        timed = bool(m.group("h") or m.group("word"))
        hm = _hm(m, now) if timed else None
        h, mi = hm or (9, 0)
        when = now.replace(hour=h % 24, minute=mi, second=0, microsecond=0) + dt.timedelta(days=(d - now.weekday()) % 7)
        if when <= now:
            when += dt.timedelta(days=7)
        return Parsed(f"at:{when.timestamp():.0f}", when.timestamp(), when.strftime("%a %H:%M"), _clean_rest(text, m.span()))

    m = re.search(rf"\b(today|tomorrow|tonight)?\s*\bat\s+(?:{_TIME})", low)
    if m:
        hm = _hm(m, now)
        if hm:
            h, mi = hm
            day = now + dt.timedelta(days=1) if m.group(1) == "tomorrow" else now
            when = day.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
            if when <= now:
                when += dt.timedelta(days=1)
            return Parsed(f"at:{when.timestamp():.0f}", when.timestamp(), when.strftime("%a %H:%M"), _clean_rest(text, m.span()))

    # "tomorrow 5pm" / "today 17:30" (no "at"): only with an explicit am/pm or hh:mm so bare numbers aren't misread
    m = re.search(r"\b(today|tomorrow|tonight)\s+(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)\b|\b(today|tomorrow|tonight)\s+(?P<h2>\d{1,2}):(?P<m2>\d{2})\b", low)
    if m:
        h = int(m.group("h") or m.group("h2"))
        mi = int(m.group("m") or m.group("m2") or 0)
        ap = (m.group("ap") or "").replace(".", "")
        if ap == "pm" and h < 12:
            h += 12
        elif ap == "am" and h == 12:
            h = 0
        if h < 24 and mi < 60:
            day = now + dt.timedelta(days=1) if "tomorrow" in m.group(0) else now
            when = day.replace(hour=h, minute=mi, second=0, microsecond=0)
            if when <= now:
                when += dt.timedelta(days=1)
            return Parsed(f"at:{when.timestamp():.0f}", when.timestamp(), when.strftime("%a %H:%M"), _clean_rest(text, m.span()))

    m = re.search(r"\btomorrow\b", low)
    if m:
        when = (now + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
        return Parsed(f"at:{when.timestamp():.0f}", when.timestamp(), "tomorrow 09:00", _clean_rest(text, m.span()))
    return None
