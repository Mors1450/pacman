"""Evening summary (blueprint 559): what got done today, what's stuck or waiting for you, and what's on tomorrow.

Built only from Pakman's own records (missions, background jobs, plans, homework, reminders, the calendar you connected,
AI usage, security alerts) - nothing is guessed, and a section with nothing in it is simply left out. build() returns
(spoken, shown) like the morning briefing: a short paragraph to speak and a fuller screen version."""
from __future__ import annotations

import datetime as dt
import time


def _day_bounds(now: float) -> tuple[float, float, float]:
    d = dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    start = d.timestamp()
    return start, (d + dt.timedelta(days=1)).timestamp(), (d + dt.timedelta(days=2)).timestamp()


def _q(app, sql: str, args: tuple = ()) -> list:
    try:
        return app.db.query(sql, args)
    except Exception:  # noqa: BLE001 - a table that doesn't exist yet just means "nothing there"
        return []


def build(app, now: float | None = None) -> tuple[str, str]:
    now = now or time.time()
    start, tomorrow, after = _day_bounds(now)
    said, shown = [], [f"Evening summary - {time.strftime('%A %B %d', time.localtime(now))}"]

    done_m = _q(app, "SELECT objective FROM op_missions WHERE status='completed' AND updated>=?", (start,))
    done_b = _q(app, "SELECT prompt FROM background_jobs WHERE status='done' AND ended>=?", (start,))
    done_p = _q(app, "SELECT goal FROM plans WHERE status='done' AND updated>=?", (start,))
    done_h = _q(app, "SELECT title FROM homework WHERE status='done' AND synced>=?", (start,))
    finished = [r["objective"] for r in done_m] + [r["prompt"] for r in done_b] + [r["goal"] for r in done_p] + [r["title"] for r in done_h]
    if finished:
        shown.append("Done today:\n" + "\n".join(f"  - {' '.join(str(x).split())[:90]}" for x in finished[:10])
                     + (f"\n  ... and {len(finished) - 10} more" if len(finished) > 10 else ""))
        said.append(f"Today I finished {len(finished)} job{'s' if len(finished) != 1 else ''}"
                    + (f", including {' '.join(str(finished[0]).split())[:60]}." if finished else "."))

    stuck = [f"{r['objective']} ({r['status'].replace('_', ' ')})" for r in
             _q(app, "SELECT objective, status FROM op_missions WHERE status IN ('awaiting_approval','blocked','failed','partially_completed') "
                     "AND updated>=?", (start - 86400,))]
    stuck += [f"{r['prompt']} ({r['status']})" for r in
              _q(app, "SELECT prompt, status FROM background_jobs WHERE status IN ('failed','interrupted') AND COALESCE(ended, created)>=?", (start,))]
    if stuck:
        shown.append("Needs you:\n" + "\n".join(f"  - {' '.join(s.split())[:100]}" for s in stuck[:8]))
        said.append(f"{len(stuck)} thing{'s need' if len(stuck) != 1 else ' needs'} you - it's on the Agents page.")

    tmr = []
    try:
        tmr += [f"{time.strftime('%H:%M', time.localtime(r['next_run']))}  {r['payload'].get('text', r['name'])}"
                for r in app.scheduler.list() if r["kind"] == "reminder" and tomorrow <= r["next_run"] < after]
    except Exception:  # noqa: BLE001
        pass
    try:
        if app.calendar.configured():
            tmr += [f"{time.strftime('%H:%M', time.localtime(e['start']))}  {e.get('summary') or 'event'}"
                    for e in app.calendar.events(tomorrow, after)]
    except Exception:  # noqa: BLE001
        pass
    tmr += [f"due  {r['course'] + ': ' if r['course'] else ''}{r['title']}" for r in
            _q(app, "SELECT course, title FROM homework WHERE status='open' AND due>=? AND due<?", (tomorrow, after))]
    if tmr:
        shown.append("Tomorrow:\n" + "\n".join(f"  {' '.join(str(x).split())[:100]}" for x in sorted(tmr)[:10]))
        said.append(f"Tomorrow you have {len(tmr)} thing{'s' if len(tmr) != 1 else ''} lined up; first is {' '.join(sorted(tmr)[0].split()[1:])[:60]}.")

    try:
        spent = float(app.usage.spend_today()) if getattr(app, "usage", None) else 0.0
        if spent >= 0.01:
            shown.append(f"AI spending today: ${spent:.2f}")
    except Exception:  # noqa: BLE001
        pass
    try:
        high = [a for a in app.security.alerts(True, 200) if str(a.get("sev")) in ("high", "critical") and float(a.get("ts") or 0) >= start]
        if high:
            shown.append(f"Security: {len(high)} alert{'s' if len(high) != 1 else ''} today worth a look (Security page).")
            said.append("There's a security alert worth a look.")
    except Exception:  # noqa: BLE001
        pass

    if len(shown) == 1:
        shown.append("A quiet day: nothing finished, nothing waiting, nothing scheduled for tomorrow.")
        said.append("Quiet day - nothing waiting for you and nothing on for tomorrow.")
    who = app.cfg.get("persona.address") or app.cfg.get("user_name") or ""
    said.insert(0, f"Here's your evening wrap-up{', ' + who if who else ''}.")
    return " ".join(said), "\n\n".join(shown)
