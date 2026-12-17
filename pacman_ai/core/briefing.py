"""Briefing: the 'good morning, here's your day' report Pakman gives on start-up, on request, or on a schedule.
build() returns (spoken, full): `spoken` is a short natural paragraph for text-to-speech, `full` is the detailed screen version."""
from __future__ import annotations

import time

from ..computer import sysinfo


def greeting(cfg, now: float | None = None) -> str:
    h = time.localtime(now or time.time()).tm_hour
    part = "Good morning" if 4 <= h < 12 else "Good afternoon" if 12 <= h < 18 else "Good evening"
    who = cfg.get("persona.address") or cfg.get("user_name") or "sir"
    return f"{part}, {who}."


def _weather(cfg) -> str:
    """Today's weather with a tip, for the city in Settings (nothing if no city is set: a guess from the IP could be wrong)."""
    loc = (cfg.get("briefing.weather_location") or "").strip()
    if not loc:
        return ""
    try:
        from ..intel.weather import forecast
        text = forecast(cfg, "today")
        return "" if text.startswith("I couldn't") else text[:300]
    except Exception:
        return ""


def build(app) -> tuple[str, str]:
    cfg = app.cfg
    now = time.time()
    said, shown = [greeting(cfg, now)], []
    shown.append(f"{greeting(cfg, now)}  It is {time.strftime('%A, %B %d, %H:%M', time.localtime(now))}.")
    said.append(f"It's {time.strftime('%A, %B %d, %I:%M %p', time.localtime(now)).replace(' 0', ' ')}.")

    w = _weather(cfg)
    if w:
        shown.append(f"Weather - {w}")
        said.append(w.replace(":", ",").replace("°C", " degrees"))

    # machine
    try:
        s = app.security.last_sample or sysinfo.SystemSampler().sample()
        bits = [f"CPU {s['cpu']:.0f}%", f"memory {s['mem_pct']:.0f}%", f"disk {s['disk_pct']:.0f}% full"]
        if s.get("battery"):
            bits.append(f"battery {s['battery']['percent']}%")
        warn = []
        if s["disk_pct"] > 90:
            warn.append("your disk is almost full")
        if s["mem_pct"] > 90:
            warn.append("memory is under pressure")
        if s.get("battery") and s["battery"]["percent"] < 20 and __import__("pacman_ai.computer.sysinfo", fromlist=["on_battery"]).on_battery(s["battery"]):
            warn.append("battery is low")
        said.append("All systems nominal." if not warn else "Heads up: " + " and ".join(warn) + ".")
        if warn:                                      # the numbers themselves live on the System page; here only what needs you
            shown.append("Heads up: " + " and ".join(warn) + f" ({', '.join(bits)}).")
    except Exception:
        pass

    # security: only what needs you, in plain words (no levels, counts of low notices or internals)
    try:
        st = app.security.status()
        recent_high = [a for a in app.security.alerts(True, 200) if str(a.get("sev")) in ("high", "critical") and now - float(a.get("ts") or now) < 86400]
        if st["level"] == "ESTOP":
            shown.append("The emergency stop is on - nothing will run until you press Resume.")
            said.append("The emergency stop is on.")
        elif not st["audit_ok"]:
            shown.append("Something changed Pakman's activity log outside Pakman - have a look on the Security page.")
            said.append("Something changed my activity log. Have a look on the Security page.")
        elif recent_high:
            shown.append(f"Security: {len(recent_high)} thing{'s' if len(recent_high) != 1 else ''} worth a look on the Security page.")
            said.append(f"{len(recent_high)} security thing{'s' if len(recent_high) != 1 else ''} worth a look when you have a minute.")
    except Exception:
        pass

    # next 24h reminders
    try:
        soon = [r for r in app.scheduler.list() if r["kind"] == "reminder" and r["next_run"] < now + 86400]
        if soon:
            shown.append("Reminders next 24h:\n" + "\n".join(
                f"  {time.strftime('%H:%M', time.localtime(r['next_run']))}  {r['payload'].get('text', r['name'])}" for r in soon[:6]))
            first = soon[0]
            said.append(f"You have {len(soon)} reminder{'s' if len(soon) != 1 else ''} today; first is {first['payload'].get('text', first['name'])} "
                        f"at {time.strftime('%I:%M %p', time.localtime(first['next_run'])).lstrip('0')}.")
    except Exception:
        pass

    # goals
    try:
        gs = app.goals.summary(5)
        if gs:
            n = len(app.goals.list("active"))
            shown.append("Active goals:\n" + gs)
            top = app.goals.list("active")[0]["title"]
            said.append(f"You have {n} active goal{'s' if n != 1 else ''}; top priority is {top}.")
    except Exception:
        pass

    # overnight research
    try:
        done = app.overnight.for_briefing()
        if done:
            names = ", ".join(r["topic"][:50] for r in done[:3])
            said.append(f"While you slept I finished {len(done)} research report{'s' if len(done) != 1 else ''}: {names}. Say 'show overnight report {done[0]['id']}' to hear it.")
            shown.append("Overnight research ready:\n" + "\n".join(f"  #{r['id']} {r['topic'][:70]}" for r in done[:6]))
    except Exception:
        pass

    # money
    try:
        spent = app.money.spent()
        lim = int(float(app.cfg.get("shopping.monthly_limit", 0) or 0) * 100)
        if spent:
            from ..intel.money import money as _m
            shown.append(f"Spending this month: {_m(spent)}" + (f" of your {_m(lim)} limit" if lim else ""))
        drops = app.db.query("SELECT name FROM wishlist WHERE target IS NOT NULL AND last IS NOT NULL AND last<=target")
        if drops:
            said.append("Price alert: " + ", ".join(d["name"] for d in drops[:3]) + " reached your target.")
            shown.append("At your target price: " + ", ".join(d["name"] for d in drops))
    except Exception:
        pass

    # business: open deals, overdue invoices, who to follow up with
    try:
        spoken_b, shown_b = app.crm.business_line()
        if spoken_b:
            said.append(spoken_b)
            shown.append("Business:\n" + shown_b)
    except Exception:
        pass

    # calendar
    try:
        line = app.calendar.briefing_line()
        if line:
            said.append(line)
            shown.append("Calendar today:\n" + app.calendar.today())
    except Exception:
        pass

    # school: homework due soon
    try:
        sch = getattr(app, "school", None)
        if sch is not None:
            due = sch.open_items(48)
            if due:
                shown.append("Due in the next 48 hours:\n" + "\n".join(f"  {d.get('course', '')}: {d.get('title', '')}  ({sch.when_text(d.get('due'))})" for d in due[:6]))
                first = due[0]
                said.append(f"You have {len(due)} assignment{'s' if len(due) != 1 else ''} due in the next two days; first is {first.get('title', 'one')}"
                            + (f" for {first['course']}" if first.get("course") else "") + ".")
    except Exception:
        pass

    # email (unread count only; never reads message bodies into the briefing)
    try:
        if app.cfg.get("briefing.mail", True) and app.mail.configured():
            n = app.mail.count_unread()
            shown.append(f"Email - {n} unread.")
            if n:
                said.append(f"You have {n} unread email{'s' if n != 1 else ''}.")
    except Exception:
        pass

    # news
    try:
        if app.cfg.get("briefing.news", False) and app.news.feeds():
            heads = app.news.headlines(2).splitlines()[:5]
            shown.append("Headlines:\n" + "\n".join(heads))
            said.append("Top story: " + heads[0].split("] ", 1)[-1] + ".")
    except Exception:
        pass

    # homework
    try:
        hw = app.school.briefing_line()
        if hw:
            said.append(hw)
            shown.append("Homework:\n" + app.school.format_open(6))
    except Exception:
        pass

    # unfinished background tasks / lessons
    try:
        bad = [t for t in app.board.recent(10) if getattr(t, "status", "") in ("failed", "error")]
        if bad:
            said.append(f"{len(bad)} background task{'s' if len(bad) != 1 else ''} failed since last time.")
    except Exception:
        pass

    said.append("What shall we do?")
    return " ".join(said), "\n".join(shown)


def night(app) -> str:
    """'Good night': tomorrow in a few lines - weather, first events, reminders, what's left on your projects."""
    import datetime as _dt
    who = app.cfg.get("persona.address") or app.cfg.get("user_name") or "sir"
    lines = [f"Good night, {who}."]
    if (app.cfg.get("briefing.weather_location") or "").strip():
        try:
            from ..intel.weather import forecast
            w = forecast(app.cfg, "tomorrow")
            if not w.startswith("I couldn't"):
                lines.append(w)
        except Exception:  # noqa: BLE001
            pass
    start = (_dt.datetime.now() + _dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    try:
        if app.calendar.configured():
            evs = app.calendar.events(start, start + 86400)[:3]
            if evs:
                lines.append("Tomorrow: " + "; ".join(app.calendar.fmt(e) for e in evs) + ".")
            else:
                lines.append("Nothing on your calendar tomorrow.")
    except Exception:  # noqa: BLE001
        pass
    try:
        rem = [j for j in app.scheduler.list() if j["kind"] == "reminder" and start <= j["next_run"] < start + 86400]
        if rem:
            lines.append("Reminders tomorrow: " + "; ".join(f"{time.strftime('%I:%M %p', time.localtime(j['next_run'])).lstrip('0')} {j['payload'].get('text', j['name'])}" for j in rem[:4]) + ".")
    except Exception:  # noqa: BLE001
        pass
    try:
        open_tasks = 0
        for g in app.goals.list("active", None, all_levels=False):
            open_tasks += sum(1 for k in app.goals.list("active", g["id"], all_levels=False))
        if open_tasks:
            lines.append(f"{open_tasks} task{'s' if open_tasks != 1 else ''} still open on your projects.")
    except Exception:  # noqa: BLE001
        pass
    lines.append("Sleep well.")
    return " ".join(lines)
