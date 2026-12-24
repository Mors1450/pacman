"""'Help me plan my week' without a model: a day-by-day view of what is FIXED (calendar events, reminders, homework due) and
where the free time is, plus the goals that still need time. It organises what Pakman knows; it doesn't invent a schedule.
Everything comes from the user's own calendar / reminders / homework / goals. Pure apart from the getters it is given."""
from __future__ import annotations

import datetime as dt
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
