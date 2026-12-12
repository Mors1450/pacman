"""Good morning from Pakman: the daily briefing, spoken out loud and shown on the Pakman screen.

Three ways it can start (Settings > You):
  briefing.on_start      once each time Pakman starts
  briefing.morning=time  at briefing.morning_time (like 07:30) if the PC is on
  briefing.morning=wake  the first time you touch the PC after 5 am, after being away 3+ hours (you just sat down / woke up)
At most one morning briefing a day. A copy goes to your phone too if the Phone page is set up.
"""
from __future__ import annotations

import re
import threading
import time

AWAY_SECS = 3 * 3600


def morning_due(cfg, now: float, idle_secs: float, last_day: str, prev_idle: float) -> bool:
    """Pure decision (testable): should the morning briefing play right now?"""
    mode = str(cfg.get("briefing.morning", "off") or "off")
    lt = time.localtime(now)
    today = time.strftime("%Y-%m-%d", lt)
    if mode == "off" or last_day == today:
        return False
    if mode == "time":
        at = str(cfg.get("briefing.morning_time", "") or "")
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", at):
            return False
        h, m = int(at[:2]), int(at[3:])
        mins_now, mins_at = lt.tm_hour * 60 + lt.tm_min, h * 60 + m
        return mins_at <= mins_now < mins_at + 120              # only within 2 hours of the time (not at 9 pm if the PC was off)
    if mode == "wake":
        # you were away a long time (prev reading) and you've just come back (idle is small now), in the morning
        return 5 <= lt.tm_hour < 12 and prev_idle >= AWAY_SECS and idle_secs < 60
    return False


class Morning:
    def __init__(self, gui, idle_fn=None, on_show=None):
        self.gui, self.app = gui, gui.app
        self.on_show = on_show                                   # brings the Pakman window to the front (the launcher's show())
        if idle_fn is None:
            from ..computer.clipboard import idle_seconds as idle_fn
        self.idle_fn = idle_fn
        self._stop = threading.Event()
        self._prev_idle = 0.0

    def start(self) -> None:
        threading.Thread(target=self._loop, name="pacman-morning", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def brief(self, why: str = "") -> str:
        from ..core import briefing
        said, shown = briefing.build(self.app)
        self.gui.morning_until = time.time() + 120               # the Pakman screen shows the big sphere while it talks you through the day
        if self.on_show and why != "start":
            try:
                self.on_show()
            except Exception:  # noqa: BLE001
                pass
        self.gui.add("pacman", shown)
        if self.app.cfg.get("voice.speak_replies", True):
            try:
                self.app.mouth().speak(said, follow=True)
            except Exception as e:  # noqa: BLE001
                self.app.audit.log("speak_error", error=str(e)[:150])
        try:
            ph = getattr(self.app, "phone", None)
            if ph is not None and ph.chats():
                ph.push("Good morning. " + shown[:3000])
        except Exception:  # noqa: BLE001
            pass
        self.app.audit.log("morning_briefing", why=why)
        return shown

    def weekly(self, now: float | None = None) -> bool:
        """The week in review, once on the chosen weekday (default Monday). digest.weekly = false turns it off."""
        now = time.time() if now is None else now
        from ..core import digest
        if not digest.weekly_due(self.app.cfg, now):
            return False
        digest.mark_weekly(self.app.cfg, now)                    # first: never twice, even if speaking fails
        spoken, full = digest.weekly(self.app, now)
        self.gui.add("pacman", full or spoken)
        if self.app.cfg.get("voice.speak_replies", True):
            try:
                self.app.mouth().speak(spoken, follow=True)
            except Exception as e:  # noqa: BLE001
                self.app.audit.log("speak_error", error=str(e)[:150])
        self.app.audit.log("weekly_digest")
        return True

    def tick(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        try:
            idle = float(self.idle_fn() or 0.0)
        except Exception:  # noqa: BLE001
            idle = 0.0
        last = str(self.app.cfg.get("briefing.morning_last", "") or "")
        prev, self._prev_idle = self._prev_idle, idle
        if morning_due(self.app.cfg, now, idle, last, prev):
            self.app.cfg.set("briefing.morning_last", time.strftime("%Y-%m-%d", time.localtime(now)))   # first: never twice
            self.brief("morning")
            return True
        return False

    def _loop(self) -> None:
        today = time.strftime("%Y-%m-%d")
        if self.app.cfg.get("briefing.on_start", False) and self.app.cfg.get("briefing.morning_last", "") != today:
            if self._stop.wait(8):                               # let the window open and the voice warm up first
                return
            try:
                self.app.cfg.set("briefing.morning_last", today)  # counts as today's briefing: at most one a day
                self.brief("start")
            except Exception as e:  # noqa: BLE001
                self.app.audit.log("briefing_error", error=str(e)[:150])
        while not self._stop.wait(20):
            try:
                self.tick()
                self.weekly()
            except Exception as e:  # noqa: BLE001
                self.app.audit.log("briefing_error", error=str(e)[:150])
