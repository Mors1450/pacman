"""Watchdog (blueprint 578): a crashed worker is restarted and audited; one stopped on purpose is left alone; a worker that
keeps crashing is given up on with an alert (no restart loop). Also checked against the app's real workers."""
import threading
import time

from base import PMCase

from pacman_ai.core.watchdog import Watchdog, attach


class Fake:
    def __init__(self, starts_ok=True):
        self.alive, self.expected, self.starts, self.starts_ok = True, True, 0, starts_ok

    def restart(self):
        self.starts += 1
        self.alive = self.starts_ok


class Logic(PMCase):
    def test_restart_leave_alone_and_give_up(self):
        alerts, clock = [], [1000.0]
        wd = Watchdog(audit=None, alert=lambda *a: alerts.append(a), max_restarts=2, now=lambda: clock[0])
        ok, off, bad = Fake(), Fake(), Fake(starts_ok=False)
        for name, f in (("ok", ok), ("off", off), ("bad", bad)):
            wd.watch(name, lambda f=f: f.expected, lambda f=f: f.alive, f.restart)
        self.assertEqual(wd.check(), [])
        ok.alive, off.alive, off.expected, bad.alive = False, False, False, False
        self.assertEqual(wd.check(), ["restarted ok", "couldn't restart bad"])
        self.assertEqual(off.starts, 0)                                   # stopped on purpose: left alone
        self.assertEqual(wd.check(), ["couldn't restart bad"])
        self.assertEqual(wd.check(), ["gave up on bad"])
        self.assertEqual(wd.check(), [])                                  # no loop, one alert
        self.assertEqual(len(alerts), 1)
        clock[0] += 4000                                                  # an hour later the count resets
        self.assertEqual({w["worker"]: w["restarts_last_hour"] for w in wd.status()}["bad"], 0)


class RealWorkers(PMCase):
    def test_a_crashed_automation_thread_comes_back(self):
        app = self.make_app()
        app.automation.start()
        self.addCleanup(app.automation.stop)
        wd = attach(app)
        self.assertNotIn("restarted automation", wd.check())
        # simulate the worker dying: the thread object is replaced by a finished one (as if _loop raised)
        dead = threading.Thread(target=lambda: None)
        dead.start()
        dead.join()
        app.automation._thread = dead
        self.assertIn("restarted automation", wd.check())
        self.assertTrue(app.automation._thread.is_alive())
        self.assertTrue(any(e.get("kind") == "watchdog_restarted" for e in app.audit.tail(10)))
        app.automation.stop()
        time.sleep(0.05)
        self.assertNotIn("restarted automation", wd.check())               # stopped on purpose: stays stopped
