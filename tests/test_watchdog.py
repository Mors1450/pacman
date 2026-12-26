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


class Stuck(PMCase):
    """Blueprint 573: a worker that is alive but stuck on one pass is reported once, never restarted twice over."""

    def test_stuck_pass_reported_once_and_not_restarted(self):
        alerts, logged, clock = [], [], [1000.0]

        class Audit:
            def log(self, kind, **kw):
                logged.append((kind, kw))
        wd = Watchdog(audit=Audit(), alert=lambda *a: alerts.append(a), now=lambda: clock[0], stuck_after=60)
        w, busy = Fake(), {"since": None}
        wd.watch("loop", lambda: w.expected, lambda: w.alive, w.restart, lambda: busy["since"], lambda: None)
        self.assertEqual(wd.check(), [])
        busy["since"] = 990.0                                             # a pass started 10 s ago: fine
        self.assertEqual(wd.check(), [])
        clock[0] = 1100.0                                                 # the same pass, 110 s later
        self.assertEqual(wd.check(), ["loop stuck"])
        self.assertEqual(wd.check(), [])                                  # one report per stuck pass
        self.assertEqual(w.starts, 0)                                     # no second copy started
        self.assertEqual(len(alerts), 1)
        self.assertIn("stuck on one pass", alerts[0][2])
        self.assertEqual([k for k, _ in logged], ["watchdog_stuck"])
        self.assertTrue(wd.status()[0]["state"].startswith("STUCK for 110 s"))
        busy["since"] = None                                              # the pass finished
        self.assertEqual(wd.check(), [])
        self.assertEqual(wd.status()[0]["state"], "running")
        busy["since"] = 1100.0                                            # a later pass that also hangs is reported again
        clock[0] = 1200.0
        self.assertEqual(wd.check(), ["loop stuck"])

    def test_a_real_blocked_event_delivery_is_found_with_its_location(self):
        app = self.make_app()
        release = threading.Event()
        self.addCleanup(release.set)

        def slow_subscriber_for_watchdog_test(ev):
            release.wait(10)
        app.events.subscribe("wdtest.*", slow_subscriber_for_watchdog_test, "wd test")
        app.events.start()
        self.addCleanup(app.events.stop)
        wd = attach(app)
        wd.stuck_after = 0.2
        app.events.emit("wdtest.ping")
        deadline = time.time() + 5
        did = []
        while time.time() < deadline and "event delivery stuck" not in did:
            time.sleep(0.1)
            did = wd.check()
        self.assertIn("event delivery stuck", did)
        ev = [e for e in app.audit.tail(20) if e.get("kind") == "watchdog_stuck"]
        self.assertTrue(ev, "stuck worker was not audited")
        self.assertIn("test_watchdog.py", str(ev[-1]))
        self.assertIn("slow_subscriber_for_watchdog_test", str(ev[-1]))
        self.assertTrue(app.events._worker.is_alive())
        status = {w["worker"]: w["state"] for w in wd.status()}
        self.assertTrue(status["event delivery"].startswith("STUCK"), status)
        release.set()
        deadline = time.time() + 5
        while time.time() < deadline and app.events._busy_since is not None:
            time.sleep(0.05)
        self.assertIsNone(app.events._busy_since)
        self.assertEqual({w["worker"]: w["state"] for w in wd.status()}["event delivery"], "running")
        print(f"\nREAL STUCK WORKER: {ev[-1]['data']['at']}")
