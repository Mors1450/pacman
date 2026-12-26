"""Proactive nudges: Pakman notices things worth telling you without being asked (full disk, low battery, a week without a backup, an
event about to start...). At most `proactive.max_per_day` nudges a day, each kind at most once per day, never while the emergency stop is on."""
from __future__ import annotations

import time

from ..computer import sysinfo


class Proactive:
    def __init__(self, app):
        self.app = app
        self.sent: dict[str, float] = {}

    def candidates(self, sample: dict | None = None) -> list[tuple[str, str]]:
        app = self.app
        out = []
        s = sample or app.security.last_sample or sysinfo.SystemSampler().sample()
        if s.get("disk_pct", 0) > 90:
            out.append(("disk", f"Your disk is {s['disk_pct']:.0f}% full. Say 'what can I clean up' and I'll show you what's safe to remove."))
        if s.get("mem_pct", 0) > 92:
            out.append(("mem", f"Memory is at {s['mem_pct']:.0f}%. Say 'what's running' and I'll find the hog."))
        b = s.get("battery")
        if b and b["percent"] < int(app.cfg.get("events.battery_low", 15) or 15) and sysinfo.on_battery(b):
            out.append(("battery", f"Battery is at {b['percent']}% and not charging."))
        if s.get("uptime", 0) > 14 * 86400:
            out.append(("uptime", f"This machine has been up {sysinfo.fmt_uptime(s['uptime'])}. A reboot would apply pending updates."))
        try:
            snaps = app.backups.list()
            newest = max(x["time"] for x in snaps) if snaps else None
            if newest is not None and time.time() - newest > 7 * 86400:
                out.append(("backup", "It's been over a week since I last backed myself up. Say 'make a backup'."))
        except Exception:
            pass
        try:
            from .. import paths
            exports = list(paths.sub("backups").glob("pacman-full-*.pmbak"))
            if app.memory.count() > 25 and (not exports or time.time() - max(p.stat().st_mtime for p in exports) > 21 * 86400):
                out.append(("export", "You haven't made a full backup of everything I know in a while. Say 'back up everything' - it's one file you can move to a new PC."))
        except Exception:
            pass
        try:
            n = len(app.security.alerts(True, 50))
            if n >= 3:
                out.append(("alerts", f"{n} security alerts are waiting for your review."))
        except Exception:
            pass
        try:                                       # subscriptions about to renew (from your own imported/added transactions)
            from ..intel.money import money as _fmt
            for r in app.money.renewals_soon(int(app.cfg.get("money.renewal_warn_days", 3))):
                out.append((f"renewal:{r['name']}", f"{r['name'].title()} ({_fmt(r['amount'])}, {r['period']}) should renew around "
                                                    f"{r['next'].strftime('%b %d')}. Cancel before then if you don't use it."))
        except Exception:
            pass
        try:
            out += app.repos.attention()
        except Exception:
            pass
        try:
            out += app.health.warnings()
            out += app.routines.suggestions()
        except Exception:
            pass
        return out

    # ---- signals that need a little history: stuck on one error, long stretch without a break

    def _stuck(self, now: float | None = None) -> list[tuple[str, str]]:
        """The same error showing up on your screen again and again for 10+ minutes (needs screen history turned on)."""
        import re
        app = self.app
        if not app.cfg.get("nudges.stuck", True) or not app.cfg.get("history.screen", False):
            return []
        from ..computer.history import ERRORISH
        now = now or time.time()
        mins = float(app.cfg.get("nudges.stuck_minutes", 10))
        rows = app.db.query("SELECT ts, text FROM hist WHERE kind='screen' AND ts>? ORDER BY ts", (now - 45 * 60,))
        seen: dict[str, list[float]] = {}
        for r in rows:
            for line in (r["text"] or "").splitlines():
                if ERRORISH.search(line) and 12 <= len(line.strip()) <= 220:
                    key = re.sub(r"\d+", "#", line.strip().lower())[:90]
                    seen.setdefault(key, []).append(r["ts"])
                    break
        out = []
        for key, ts in seen.items():
            if len(ts) >= 3 and ts[-1] - ts[0] >= mins * 60 and now - ts[-1] < 15 * 60:
                out.append((f"stuck:{key[:40]}", f"You've had the same error on screen for about {(ts[-1] - ts[0]) / 60:.0f} minutes: \"{key[:90]}\". "
                                                  "Want me to look into it? Say 'explain this error'."))
                break
        return out

    def _breaks(self, now: float | None = None) -> list[tuple[str, str]]:
        """You've been at the computer a long time without a proper break (needs presence sensing)."""
        app = self.app
        pr = getattr(app, "presence", None)
        if pr is None or not app.cfg.get("nudges.breaks", True) or pr.at_desk() is not True:
            return []
        mins = pr.desk_minutes()
        limit = float(app.cfg.get("nudges.break_after_minutes", 110))
        if mins < limit:
            return []
        h = time.localtime(now or time.time()).tm_hour
        hrs = f"{mins / 60:.1f}".rstrip("0").rstrip(".")
        if 12 <= h < 14 or 18 <= h < 20:
            return [("meal", f"You've been at it for {hrs} hours and it's {'lunch' if h < 15 else 'dinner'} time. Go eat something - I'll hold the fort.")]
        return [("break", f"You've been at the computer for {hrs} hours straight. Stand up, stretch, drink some water - five minutes.")]

    def tick(self, sample: dict | None = None) -> list[str]:
        app = self.app
        if app.guardian.estopped:
            return []
        from ..interface.handsfree import in_quiet_hours
        nudges = app.nudges
        pr = getattr(app, "presence", None)
        active = True if pr is None or pr.at_desk() is None else bool(pr.at_desk())
        nudges.settle(active)
        quiet = in_quiet_hours(str(app.cfg.get("voice.quiet_hours", "23:00-07:00")), time.localtime())
        try:
            focus = bool(app.focus.active())
        except Exception:  # noqa: BLE001
            focus = False
        delivered = []
        cands = list(self.candidates(sample))
        try:
            cands += self._stuck() + self._breaks()
        except Exception:  # noqa: BLE001
            pass
        for key, msg in cands:
            ok, why = nudges.allowed(key, quiet=quiet, focus=focus)
            if not ok:
                continue
            self.sent[key] = time.strftime("%Y-%m-%d")
            nudges.sent(key)
            app.notifier.send("Pakman", msg, "normal")
            app.bus.publish("proactive", text=msg, key=key)
            if app.voice and app.cfg.get("voice.speak_replies", True) and not quiet and not focus:
                app.voice.speak(msg, follow=True)               # follow=True: "thanks" / "not now" can be said without the wake word
            delivered.append(msg)
        return delivered
