"""The weekly look-back, spoken: what got done, what you earned and spent, how focused you were, where the business stands, what's coming.

The daily one is the briefing (core/briefing.py). Each section is independent: if one source has nothing or fails, the others still speak."""
from __future__ import annotations

import time


def weekly(app, now: float | None = None) -> tuple[str, str]:
    now = now or time.time()
    said = ["Here's your week."]
    shown = [f"Week ending {time.strftime('%A, %B %d', time.localtime(now))}"]

    def add(spoken: str, full: str = "") -> None:
        if spoken:
            said.append(spoken)
            shown.append(full or spoken)

    try:                                                   # work PacMan did for you (counted from the tamper-evident audit log)
        done = failed = 0
        for e in app.audit.tail(3000):
            if e.get("kind") == "task_end" and e.get("ts", 0) >= now - 7 * 86400 and (e.get("data") or {}).get("backend") != "fast":
                if (e.get("data") or {}).get("ok"):
                    done += 1
                else:
                    failed += 1
        if done or failed:
            add(f"I completed {done} task{'s' if done != 1 else ''} for you" + (f" and {failed} didn't work out." if failed else "."))
    except Exception:  # noqa: BLE001
        pass
    try:                                                   # business
        s, f = app.crm.week_line()
        add(s, "Business: " + f)
        sp, fu = app.crm.business_line()
        if sp:
            add(sp, fu)
    except Exception:  # noqa: BLE001
        pass
    try:                                                   # money
        from ..intel.money import money
        inc = app.db.one("SELECT coalesce(sum(cents),0) AS v FROM ledger WHERE cents>0 AND day>=?", (time.strftime("%Y-%m-%d", time.localtime(now - 7 * 86400)),))["v"]
        out = app.db.one("SELECT coalesce(sum(-cents),0) AS v FROM ledger WHERE cents<0 AND day>=?", (time.strftime("%Y-%m-%d", time.localtime(now - 7 * 86400)),))["v"]
        if inc or out:
            add(f"You brought in {money(inc)} and spent {money(out)}.", f"Money (7 days): in {money(inc)}, out {money(out)}")
    except Exception:  # noqa: BLE001
        pass
    try:                                                   # focus
        txt = app.focus.stats(7)
        if txt and not txt.lower().startswith("no "):
            add(txt.splitlines()[0][:160], "Focus:\n" + txt)
    except Exception:  # noqa: BLE001
        pass
    try:                                                   # what's coming
        up = app.calendar.upcoming(7)
        if up and "nothing" not in up.lower() and "no " not in up.lower()[:4]:
            add("Coming up this week: " + up.splitlines()[0][:140], "Coming up:\n" + up)
        soon = [r for r in app.scheduler.list() if r["kind"] == "reminder" and r["next_run"] < now + 7 * 86400]
        if soon:
            add(f"You have {len(soon)} reminder{'s' if len(soon) != 1 else ''} set for the week ahead.")
    except Exception:  # noqa: BLE001
        pass
    try:                                                   # a shortcut you'd probably like
        h = app.phrases.hint()
        if h:
            add(h)
    except Exception:  # noqa: BLE001
        pass
    if len(said) == 1:
        said.append("It was a quiet week - nothing to report yet.")
        shown.append("(nothing recorded)")
    return " ".join(said), "\n".join(shown)


def weekly_due(cfg, now: float | None = None) -> bool:
    """True once per week, on `digest.weekly_day` (0 = Monday), after you've been greeted."""
    if not cfg.get("digest.weekly", True):
        return False
    t = time.localtime(now or time.time())
    if t.tm_wday != int(cfg.get("digest.weekly_day", 0)):
        return False
    stamp = f"{t.tm_year}-{time.strftime('%W', t)}"
    return cfg.get("digest.last_weekly", "") != stamp


def mark_weekly(cfg, now: float | None = None) -> None:
    t = time.localtime(now or time.time())
    cfg.set("digest.last_weekly", f"{t.tm_year}-{time.strftime('%W', t)}")
