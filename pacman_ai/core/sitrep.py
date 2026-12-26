"""'Status report' / 'what needs my attention': the situation RIGHT NOW. This is not the morning briefing (weather, the day's
reminders); it is what Pakman is doing and what is waiting on the user.

Every line comes from Pakman's own records or a live reading. Nothing is guessed, and a section with nothing to say is left
out. Order: what is waiting on the user, then what is stuck, then what is running, then the machine.

build(app) -> (spoken, shown). Spoken is short; shown has the details. Read-only: it never starts, retries or approves anything."""
from __future__ import annotations

import json
import time

DAY = 86400


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def build(app, now: float | None = None) -> tuple[str, str]:
    now = now or time.time()
    shown: list[str] = []
    said: list[str] = []
    needs_you = 0

    # 1. waiting on the user: approvals, and steps that may or may not have happened
    try:
        pend = app.broker.pending()
        if pend:
            needs_you += len(pend)
            shown.append(f"Waiting for your OK ({len(pend)}): " + "; ".join(str(getattr(p, "summary", "") or p)[:90] for p in pend[:4]))
            said.append(f"{_plural(len(pend), 'thing')} waiting for your OK.")
    except Exception:  # noqa: BLE001 - a section that can't be read is skipped, never invented
        pass
    try:
        rows = app.db.query("SELECT m.id, m.objective, s.idx FROM op_missions m JOIN op_steps s ON s.mission_id=m.id "
                            "WHERE s.status='uncertain' ORDER BY m.id DESC LIMIT 5")
        if rows:
            needs_you += len(rows)
            shown.append("Needs your decision - may or may not have happened: " +
                         "; ".join(f"mission #{r['id']} step {r['idx']} ({str(r['objective'])[:50]})" for r in rows))
            said.append(f"{_plural(len(rows), 'step')} need you to say whether they happened.")
        waiting = app.db.query("SELECT id, objective FROM op_missions WHERE status='awaiting_approval' ORDER BY id DESC LIMIT 5")
        if waiting:
            shown.append("Missions paused for approval: " + "; ".join(f"#{r['id']} {str(r['objective'])[:60]}" for r in waiting))
    except Exception:  # noqa: BLE001
        pass

    # 2. stuck in the last 24 h
    try:
        bad = app.db.query("SELECT id, objective, status FROM op_missions WHERE status IN ('failed','partial','blocked') AND updated>? "
                           "ORDER BY id DESC LIMIT 5", (now - DAY,))
        if bad:
            shown.append("Didn't finish (last 24 h): " + "; ".join(f"#{r['id']} {r['status']} - {str(r['objective'])[:60]}" for r in bad)
                         + ". Say 'retry mission N' to run the unfinished steps again.")
            said.append(f"{_plural(len(bad), 'mission')} didn't finish today.")
    except Exception:  # noqa: BLE001
        pass

    # 3. running now
    try:
        run = app.db.query("SELECT id, objective FROM op_missions WHERE status IN ('running','verifying','queued') ORDER BY id DESC LIMIT 5")
        if run:
            shown.append("Running: " + "; ".join(f"#{r['id']} {str(r['objective'])[:60]}" for r in run))
            said.append(f"{_plural(len(run), 'mission')} running.")
        done = app.db.query("SELECT COUNT(*) AS n FROM op_missions WHERE status='completed' AND updated>?", (now - DAY,))
        n_done = int(done[0]["n"]) if done else 0
        if n_done:
            shown.append(f"Finished in the last 24 h: {_plural(n_done, 'mission')}.")
    except Exception:  # noqa: BLE001
        pass
    try:
        from ..winapp import appmgr
        if appmgr.steam_root() is not None:
            prog = appmgr.progress()
            if prog and not prog.startswith("Nothing") and not prog.startswith("I don't"):
                shown.append("Downloads: " + prog)
                said.append("A download is going in Steam.")
    except Exception:  # noqa: BLE001
        pass

    # 4. the machine and security: only what needs attention
    try:
        st = app.security.status()
        if st.get("level") == "ESTOP":
            needs_you += 1
            shown.insert(0, "The emergency stop is ON - nothing runs until you press Resume.")
            said.insert(0, "The emergency stop is on.")
        recent = [a for a in app.security.alerts(True, 200) if str(a.get("sev")) in ("high", "critical") and now - float(a.get("ts") or now) < DAY]
        if recent:
            shown.append(f"Security: {_plural(len(recent), 'alert')} worth a look on the Security page.")
            said.append(f"{_plural(len(recent), 'security alert')} worth a look.")
    except Exception:  # noqa: BLE001
        pass
    try:
        from ..computer import sysinfo
        s = app.security.last_sample or sysinfo.SystemSampler().sample()
        warn = []
        if s.get("disk_pct", 0) > 90:
            warn.append(f"disk {s['disk_pct']:.0f}% full")
        if s.get("mem_pct", 0) > 90:
            warn.append(f"memory {s['mem_pct']:.0f}% used")
        if s.get("cpu", 0) > 90:
            warn.append(f"CPU at {s['cpu']:.0f}%")
        b = s.get("battery")
        if b and b.get("percent", 100) < 20 and sysinfo.on_battery(b):
            warn.append(f"battery {b['percent']}%")
        if warn:
            shown.append("PC: " + ", ".join(warn) + ".")
            said.append("Heads up: " + " and ".join(warn) + ".")
    except Exception:  # noqa: BLE001
        pass
    try:
        soon = [r for r in app.scheduler.list() if r["kind"] == "reminder" and now <= r["next_run"] < now + 3600]
        if soon:
            shown.append("Within the hour: " + "; ".join(f"{time.strftime('%H:%M', time.localtime(r['next_run']))} "
                                                         f"{r['payload'].get('text', r['name'])}" for r in soon[:4]))
            said.append(f"{_plural(len(soon), 'reminder')} within the hour.")
    except Exception:  # noqa: BLE001
        pass

    if not shown:
        return "All quiet - nothing needs you right now.", "All quiet - nothing needs you right now: no approvals, nothing stuck or running, the PC is fine."
    head = "Nothing needs you; " if not needs_you else ""
    spoken = (head + " ".join(said)).strip() or "Here's where things stand."
    return spoken, "\n".join(shown)


def as_json(app) -> str:
    spoken, shown = build(app)
    return json.dumps({"spoken": spoken, "shown": shown})
