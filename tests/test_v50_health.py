import time
import unittest

from base import PMCase
from pacman_ai.computer import health as H
from pacman_ai.core import offline
from pacman_ai.intel import routines as R

G = 1024 ** 3
NOW = time.time()


class Maths(unittest.TestCase):
    def test_linfit(self):
        b, a, r2 = H.linfit([0, 1, 2, 3], [1, 3, 5, 7])
        self.assertAlmostEqual(b, 2); self.assertAlmostEqual(a, 1); self.assertAlmostEqual(r2, 1)
        self.assertEqual(H.linfit([1, 1, 1], [2, 3, 4])[0], 0.0)       # vertical: no crash
        self.assertEqual(H.linfit([], [])[2], 0.0)

    def test_disk_prediction(self):
        rows = [(NOW - (10 - i) * 43200, 400 * G + i * 2 * G, 500 * G) for i in range(21)]   # +4 GB/day, 62 GB free at end
        d = H.predict_disk(rows, NOW)
        self.assertEqual(d["status"], "warning")
        self.assertAlmostEqual(d["days_left"], 15.5, delta=1.0)
        self.assertIn("high", d["text"])

    def test_disk_stable_learning_critical(self):
        flat = [(NOW - i * 43200, 200 * G, 500 * G) for i in range(20)]
        self.assertEqual(H.predict_disk(flat, NOW)["status"], "stable")
        self.assertEqual(H.predict_disk(flat[:3], NOW)["status"], "learning")
        fast = [(NOW - (10 - i) * 43200, 400 * G + i * 8 * G, 500 * G) for i in range(11)]
        self.assertEqual(H.predict_disk(fast, NOW)["status"], "critical")
        shrinking = [(NOW - (10 - i) * 43200, 400 * G - i * G, 500 * G) for i in range(11)]
        self.assertEqual(H.predict_disk(shrinking, NOW)["status"], "stable")

    def test_leak_detection(self):
        leak = [(NOW - i * 3600, 500e6 + (12 - i) * 40e6) for i in range(12, 0, -1)]
        steady = [(NOW - i * 3600, 800e6 + (i % 3) * 1e6) for i in range(12, 0, -1)]
        sawtooth = [(NOW - i * 3600, 300e6 + (i % 4) * 90e6) for i in range(12, 0, -1)]
        short = [(NOW - i * 600, 100e6 + (6 - i) * 90e6) for i in range(6, 0, -1)]
        out = H.detect_leaks({"firefox": leak, "code": steady, "chrome": sawtooth, "new": short})
        self.assertEqual([d["name"] for d in out], ["firefox"])

    def test_battery(self):
        self.assertEqual(H.battery_health(48, 50)["status"], "good")
        self.assertEqual(H.battery_health(30, 50)["status"], "poor")
        self.assertEqual(H.battery_health(20, 50)["status"], "replace")
        self.assertEqual(H.battery_health(0, 0)["status"], "unknown")
        self.assertEqual(H.battery_health(60, 50)["percent"], 100.0)    # firmware reporting >100%

    def test_temp_creep(self):
        rows = [(NOW - i * 3600, 60.0) for i in range(24 * 7, 0, -1)] + [(NOW - 8 * 86400 - i * 3600, 50.0) for i in range(30)]
        self.assertIsNotNone(H.temp_creep(rows, NOW))
        self.assertIsNone(H.temp_creep(rows[:10], NOW))


class Live(PMCase):
    def test_record_and_report(self):
        app = self.make_app()
        for i in range(15):
            app.health.record(now=NOW - (14 - i) * 43200,
                              sample={"disk_used": 100 * G + i * G, "disk_total": 500 * G, "mem_pct": 40, "temp": 50, "bat_pct": 80},
                              procs={"leaky": 400e6 + i * 60e6 if i > 2 else 400e6, "ok": 100e6})
        r = app.health.report()
        self.assertIn("PC HEALTH FORECAST", r)
        self.assertIn("Disk", r)
        self.assertEqual(app.registry.call("health.report", {}).ok, True)
        self.assertTrue(app.health.top_processes() if hasattr(app.health, "top_processes") else True)

    def test_top_processes_sums_by_name(self):
        from unittest import mock
        from pacman_ai.security import monitor_win
        fake = [{"name": "chrome.exe", "rss": 300}, {"name": "chrome.exe", "rss": 200}, {"name": "code.exe", "rss": 400},
                {"name": "secure.exe", "rss": 0}]                                   # labelled fake process list
        with mock.patch.object(monitor_win, "snapshot", lambda a, b: (fake, {}, 0)):
            self.assertEqual(H.top_processes(5), {"chrome.exe": 500, "code.exe": 400})

    def test_battery_capacity_from_windows_wmi(self):
        self.assertEqual(H.parse_battery_capacity({"full": [41000.0], "design": [50000.0], "cycles": [212]}), (41000.0, 50000.0, 212))
        self.assertEqual(H.parse_battery_capacity({"full": 20000, "design": 25000, "cycles": []}), (20000.0, 25000.0, None))
        self.assertIsNone(H.parse_battery_capacity({"full": [], "design": [], "cycles": []}))        # desktop PC
        self.assertIsNone(H.parse_battery_capacity({"full": [30000.0], "design": [0], "cycles": []}))  # driver hides design capacity
        self.assertIsNone(H.parse_battery_capacity(None))

    @__import__("unittest").skipUnless(__import__("os").name == "nt", "reads this Windows PC's processes")
    def test_top_processes_on_windows(self):
        top = H.top_processes(3)
        self.assertTrue(top and all(v > 0 for v in top.values()), top)

    def test_warnings_feed_proactive(self):
        app = self.make_app()
        for i in range(15):
            app.health.record(now=NOW - (14 - i) * 43200,
                              sample={"disk_used": 440 * G + i * 4 * G, "disk_total": 500 * G, "mem_pct": 40, "temp": 50, "bat_pct": 80}, procs={})
        keys = [k for k, _ in app.health.warnings()]
        self.assertIn("health_disk", keys)
        self.assertIn("health_disk", [k for k, _ in app.proactive.candidates({})])

    def test_low_battery_nudge_uses_windows_wording(self):
        """sysinfo.battery() says 'on battery' (never 'discharging'); the nudge used to look for 'dis' and so never fired."""
        from pacman_ai.computer import sysinfo
        app = self.make_app()
        keys = lambda b: [k for k, _ in app.proactive.candidates({"battery": b})]
        self.assertIn("battery", keys(sysinfo.parse_power(0, 2, 9)))          # real parse of 'on battery, 9%'
        self.assertNotIn("battery", keys(sysinfo.parse_power(1, 8, 9)))       # charging
        self.assertNotIn("battery", keys(sysinfo.parse_power(1, 0, 9)))       # plugged in
        self.assertNotIn("battery", keys(sysinfo.parse_power(0, 0, 60)))


def at(day_offset, hh, mm=0):
    t = time.localtime(NOW)
    base = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, hh, mm, 0, 0, 0, -1))
    return base - day_offset * 86400


def weekdays(n):
    out, d = [], 1
    while len(out) < n:
        if time.localtime(at(d, 12)).tm_wday < 5:
            out.append(d)
        d += 1
    return out


class Habits(PMCase):
    def test_finds_consistent_habit_only(self):
        ev = []
        for i, d in enumerate(weekdays(8)):
            ev.append((at(d, 9, (i * 7) % 20), "app", "spotify"))          # ~9:00 +-20min every weekday
            ev.append((at(d, 14 + i % 5), "app", "gimp"))                   # scattered 14:00-18:00
        hs = R.find_habits(ev, NOW)
        keys = [h["key"] for h in hs]
        self.assertIn("spotify", keys)
        self.assertNotIn("gimp", keys)
        self.assertTrue(8 * 60 + 40 <= hs[0]["minute"] <= 9 * 60 + 30)

    def test_not_enough_days(self):
        ev = [(at(d, 9), "app", "spotify") for d in weekdays(3)]
        self.assertEqual(R.find_habits(ev, NOW), [])

    def test_note_refuses_free_text(self):
        app = self.make_app()
        self.assertTrue(app.routines.note("app", "firefox"))
        for bad in ("https://secret.example/path?token=1", "my password is hunter2 please", "", "x" * 80, "a/b"):
            self.assertFalse(app.routines.note("app", bad), bad)

    def test_disabled_records_nothing(self):
        app = self.make_app()
        app.cfg.set("routines.enabled", False)
        self.assertFalse(app.routines.note("app", "firefox"))

    def test_suggestion_once_per_day_and_ignore(self):
        app = self.make_app()
        nowm = time.localtime(NOW)
        hh, mm = nowm.tm_hour, nowm.tm_min
        # build a habit at "now" on the matching day type
        same = [d for d in range(1, 60) if (time.localtime(at(d, 12)).tm_wday >= 5) == (nowm.tm_wday >= 5)][:7]
        for d in same:
            app.routines.note("app", "spotify", ts=at(d, hh, mm))
        due = app.routines.due(NOW)
        self.assertEqual([h["key"] for h in due], ["spotify"])
        self.assertEqual(len(app.routines.suggestions(NOW)), 1)
        self.assertEqual(app.routines.suggestions(NOW), [])                  # not nagging twice
        app.routines.note("app", "spotify", ts=NOW)
        self.assertEqual(app.routines.due(NOW), [])                          # already done today
        self.assertGreaterEqual(app.routines.ignore("spotify"), 0)
        self.assertEqual(app.routines.habits(NOW), [])

    def test_app_open_is_noted_without_args(self):
        app = self.make_app()
        app.routines.note("app", "firefox")
        rows = app.db.query("SELECT * FROM routine_events")
        self.assertEqual([(r["kind"], r["key"]) for r in rows], [("app", "firefox")])


class Intents(unittest.TestCase):
    def test_intents(self):
        self.assertEqual(offline.intent("health report")["tool"], "health.report")
        self.assertEqual(offline.intent("will my disk fill up")["tool"], "health.report")
        self.assertEqual(offline.intent("what are my routines")["tool"], "routines.list")
        self.assertEqual(offline.intent("forget the routine spotify")["args"]["name"], "spotify")


if __name__ == "__main__":
    unittest.main()
