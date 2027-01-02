"""'Help me plan my week' without a model: a day-by-day view of what is FIXED (calendar events, reminders, homework due) and
where the free time is, plus the goals that still need time. It organises what Pakman knows; it doesn't invent a schedule.
Everything comes from the user's own calendar / reminders / homework / goals. Pure apart from the getters it is given."""
from __future__ import annotations

import datetime as dt
import re
import time

BUSY_DAY = 4          # events on a day before it counts as busy


def plan_week(events, reminders, homework, goals, now: float | None = None, days: int = 7, calendar_connected: bool = True) -> str:
    """events: [{start, end, summary, allday}]  reminders: [{next_run, text}]  homework: [{due, title, course}]  goals: [{title}]"""
    now = time.time() if now is None else now
    start = dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    out, free_days = [], []
    for d in range(days):
        lo = (start + dt.timedelta(days=d)).timestamp()
        hi = lo + 86400
        items = []
        for e in events:
            if lo <= e["start"] < hi:
                t = "all day" if e.get("allday") else time.strftime("%I:%M %p", time.localtime(e["start"])).lstrip("0")
                items.append((e["start"], f"{t}  {e.get('summary', 'event')}"))
        for r in reminders:
            if lo <= float(r.get("next_run") or 0) < hi:
                items.append((r["next_run"], time.strftime("%I:%M %p", time.localtime(r["next_run"])).lstrip("0") + f"  reminder: {r.get('text', '')}"))
        for h in homework:
            if h.get("due") and lo <= float(h["due"]) < hi:
                items.append((h["due"], f"DUE  {h.get('title', 'homework')}" + (f" ({h['course']})" if h.get("course") else "")))
        label = "Today" if d == 0 else ("Tomorrow" if d == 1 else (start + dt.timedelta(days=d)).strftime("%A %b %d"))
        events_today = sum(1 for e in events if lo <= e["start"] < hi)
        if not items:
            free_days.append(label)
            out.append(f"{label}: free")
            continue
        tag = "  (busy)" if events_today >= BUSY_DAY else ""
        out.append(f"{label}:{tag}")
        out += [f"  {txt}" for _t, txt in sorted(items)]
    overdue = [h for h in homework if h.get("due") and float(h["due"]) < now]
    if overdue:
        out.insert(0, "Overdue: " + ", ".join(h.get("title", "homework") for h in overdue[:5]))
    if goals:
        names = [g.get("title", "") for g in goals[:6] if g.get("title")]
        if names:
            room = (" - your free days: " + ", ".join(free_days[:4])) if free_days else ""
            out.append("Goals that still need time: " + ", ".join(names) + room + ".")
    if not calendar_connected:
        out.append("(No calendar connected - connect one to see your fixed events here.)")
    elif not events and not reminders and not homework:
        out.append("(Nothing on your calendar, reminders or homework this week.)")
    return "\n".join(out)


def _hhmm(s: str, default: tuple[int, int]) -> tuple[int, int]:
    try:
        h, m = str(s).split(":")
        return max(0, min(23, int(h))), max(0, min(59, int(m)))
    except (ValueError, AttributeError):
        return default


def study_slots(homework, events, now: float, days: int = 7, window=("16:00", "21:00"), minutes: int = 45,
                per_item: int = 2, per_day: int = 2) -> tuple[list[dict], list[str]]:
    """Blueprint 374: study sessions placed in FREE time before each deadline. Returns (sessions, problems).
    sessions: [{start, end, title}]. Earliest deadline first; a session never overlaps a calendar event, never starts after the
    item's due time, never sits in the past, and a day gets at most `per_day` sessions. Items with no free slot are reported,
    never squeezed in."""
    (h0, m0), (h1, m1) = _hhmm(window[0], (16, 0)), _hhmm(window[1], (21, 0))
    length = max(15, int(minutes)) * 60
    busy = sorted((float(e["start"]), float(e.get("end") or e["start"] + 3600)) for e in events)
    start_day = dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    taken: list[tuple[float, float]] = []
    per_date: dict[str, int] = {}
    sessions, problems = [], []
    todo = sorted((h for h in homework if h.get("due") and float(h["due"]) > now), key=lambda h: float(h["due"]))
    for h in todo:
        due, placed = float(h["due"]), 0
        for d in range(days):
            if placed >= per_item:
                break
            day = start_day + dt.timedelta(days=d)
            key = day.strftime("%Y-%m-%d")
            t = day.replace(hour=h0, minute=m0).timestamp()
            end_window = day.replace(hour=h1, minute=m1).timestamp()
            while t + length <= end_window and placed < per_item and per_date.get(key, 0) < per_day:
                s, e = t, t + length
                if s < now or e > due:
                    t += 900
                    continue
                clash = next((b for b in busy + taken if s < b[1] and e > b[0]), None)
                if clash:
                    t = max(t + 900, clash[1])
                    continue
                taken.append((s, e))
                per_date[key] = per_date.get(key, 0) + 1
                sessions.append({"start": s, "end": e, "title": h.get("title", "homework") + (f" ({h['course']})" if h.get("course") else "")})
                placed += 1
                break                                            # one session per item per day: spread the work out
        if placed < per_item:
            problems.append(f"{h.get('title', 'homework')}: only {placed} of {per_item} sessions fit in your free time before it's due")
    return sorted(sessions, key=lambda x: x["start"]), problems


def describe_study(sessions, problems, window) -> str:
    if not sessions and not problems:
        return "No homework with a due date in the next week - nothing to plan."
    out = [f"Suggested study sessions (free time between {window[0]} and {window[1]}, around your calendar):"]
    last = ""
    for s in sessions:
        day = time.strftime("%A %b %d", time.localtime(s["start"]))
        if day != last:
            out.append(day + ":")
            last = day
        out.append(f"  {time.strftime('%I:%M %p', time.localtime(s['start'])).lstrip('0')}-"
                   f"{time.strftime('%I:%M %p', time.localtime(s['end'])).lstrip('0')}  {s['title']}")
    out += [f"Doesn't fit: {p}" for p in problems]
    out.append("Nothing was added. Say 'add the study plan as reminders' to get a reminder for each session.")
    return "\n".join(out)


def _duration(text: str, default: int = 60) -> int:
    """'for an hour' / 'for 30 minutes' / 'for 2 hours' / '90 min' -> minutes."""
    low = (text or "").lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hours?|m|min|mins|minutes?)\b", low)
    if m:
        n = float(m.group(1))
        return max(5, int(n * 60 if m.group(2).startswith("h") else n))
    if re.search(r"\b(?:an|one) hour\b", low):
        return 60
    if re.search(r"\bhalf an hour\b", low):
        return 30
    return default


def free_check(events, start: float, minutes: int, label: str = "", search_hours=(8, 22)) -> str:
    """Blueprint 335 (conflict half): is [start, start+minutes) free? If not, what clashes and the nearest free slot that day."""
    end = start + minutes * 60
    span = lambda e: (float(e["start"]), float(e.get("end") or float(e["start"]) + 3600))   # noqa: E731
    clashes = [e for e in events if span(e)[0] < end and span(e)[1] > start]
    when = label or (time.strftime("%a %b %d ", time.localtime(start)) + time.strftime("%I:%M %p", time.localtime(start)).lstrip("0"))
    if not clashes:
        return f"You're free {when} for {minutes} minutes - nothing on your calendar then."
    out = [f"Not free {when}: " + "; ".join(f"{e.get('summary', 'event')} "
                                            f"({time.strftime('%I:%M %p', time.localtime(span(e)[0])).lstrip('0')}-"
                                            f"{time.strftime('%I:%M %p', time.localtime(span(e)[1])).lstrip('0')})" for e in clashes[:4])]
    day = dt.datetime.fromtimestamp(start).replace(hour=0, minute=0, second=0, microsecond=0)
    lo, hi = day.replace(hour=search_hours[0]).timestamp(), day.replace(hour=search_hours[1]).timestamp()
    best = None
    t = lo
    while t + minutes * 60 <= hi:
        busy = next((span(e) for e in events if span(e)[0] < t + minutes * 60 and span(e)[1] > t), None)
        if busy:
            t = busy[1]
            continue
        if best is None or abs(t - start) < abs(best - start):
            best = t
        t += 900
    if best is not None:
        out.append(f"Nearest free {minutes} minutes that day: {time.strftime('%I:%M %p', time.localtime(best)).lstrip('0')}.")
    else:
        out.append("That day has no free slot that long between "
                   f"{search_hours[0]}:00 and {search_hours[1]}:00.")
    return "\n".join(out)
