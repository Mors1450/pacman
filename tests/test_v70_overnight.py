import os
import threading
import time
import unittest
from pathlib import Path

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.intel import overnight as ON


def at(h, m=0, day=10):
    return time.mktime((2026, 12, day, h, m, 0, 0, 0, -1))


class FakeResearch:
    def __init__(self, home, fail=None, block=None):
        self.home, self.fail, self.block, self.calls = Path(home), fail, block, []

    def run(self, topic, depth="normal"):
        self.calls.append((topic, depth))
        if self.block:
            self.block.wait(10)
        if self.fail == "boom":
            raise ConnectionRefusedError("[Errno 111] Connection refused")
        if self.fail == "offline":
            return "I couldn't retrieve any usable sources (are you online?)", ""
        p = self.home / f"report-{len(self.calls)}.md"
        p.write_text(f"# Research: {topic}\n\nSummary text about {topic}.\n", encoding="utf-8")
        return f"Summary text about {topic}.\n\nSources checked: [1] example.org (80)\nFull report: {p}", str(p)


class Night(PMCase):
    def build(self, research=None, **cfg):
        app = self.make_app()
        for k, v in cfg.items():
            app.cfg.set(k.replace("__", "."), v)
        self.clock = [at(2)]
        self.sent = []
        self.estop = [False]
        self.research = research or FakeResearch(self.home)
        ov = ON.Overnight(app.db, app.cfg, self.research, lambda t, m: self.sent.append((t, m)), lambda: self.estop[0], now=lambda: self.clock[0])
        return app, ov

    def finish(self, ov):
        for t in ov._threads:
            t.join(10)

    def status(self, app, rid=None):
        q = "SELECT status FROM overnight " + ("WHERE id=?" if rid else "ORDER BY id DESC LIMIT 1")
        return app.db.one(q, (rid,) if rid else ())["status"]


class Window(Night):
    def test_default_window(self):
        app, ov = self.build()
        self.assertEqual(ov.window_text(), "01:00-06:00")
        self.assertTrue(ov.in_window(at(1)))
        self.assertTrue(ov.in_window(at(5, 59)))
        self.assertFalse(ov.in_window(at(6)))
        self.assertFalse(ov.in_window(at(12)))
        self.assertFalse(ov.in_window(at(0, 59)))
        self.assertEqual(ov.window_start(at(3)), at(1))

    def test_window_across_midnight(self):
        app, ov = self.build(overnight__start="22:00", overnight__end="06:00")
        self.assertTrue(ov.in_window(at(23, 30)))
        self.assertTrue(ov.in_window(at(3)))
        self.assertFalse(ov.in_window(at(12)))
        self.assertEqual(ov.window_start(at(23, 30)), at(22))
        self.assertEqual(ov.window_start(at(3, day=11)), at(22, day=10))     # the same night, counted from yesterday evening

    def test_bad_settings_fall_back_and_equal_means_never(self):
        app, ov = self.build(overnight__start="banana", overnight__end="25:99")
        self.assertEqual(ov.window_text(), "01:00-06:00")
        app2, ov2 = self.build(overnight__start="03:00", overnight__end="03:00")
        self.assertFalse(ov2.in_window(at(3, 30)))


class Queue(Night):
    def test_queue_validation_and_dedupe(self):
        app, ov = self.build()
        self.clock[0] = at(12)
        msg = ov.queue("  the best budget SDR kits.  ", "quick")
        self.assertIn("Queued #1", msg)
        self.assertIn("01:00-06:00", msg)
        self.assertIn("Start with Windows", msg)                                # honest: Pakman must be running
        self.assertIn("already in the queue", ov.queue("The best budget SDR kits"))
        with self.assertRaisesRegex(ValueError, "What should I research"):
            ov.queue("hi")
        with self.assertRaisesRegex(ValueError, "depth"):
            ov.queue("something real", "extreme")
        self.clock[0] = at(2)
        self.assertIn("starting now", ov.queue("another topic"))

    def test_queue_limit(self):
        app, ov = self.build()
        for i in range(ON.MAX_QUEUE):
            ov.queue(f"topic number {i}")
        with self.assertRaisesRegex(ValueError, "queue is full"):
            ov.queue("one more topic")


class Running(Night):
    def test_runs_only_at_night_and_reports(self):
        app, ov = self.build()
        self.clock[0] = at(12)
        ov.queue("solar panels", "deep")
        self.assertIsNone(ov.tick())
        self.assertEqual(self.research.calls, [])
        self.clock[0] = at(1, 20)
        self.assertEqual(ov.tick(), 1)
        self.finish(ov)
        self.assertEqual(self.research.calls, [("solar panels", "deep")])
        self.assertEqual(self.status(app, 1), "done")
        row = app.db.one("SELECT * FROM overnight WHERE id=1")
        self.assertTrue(os.path.exists(row["path"]))
        self.assertIn("Summary text about solar panels", row["summary"])
        self.assertNotIn("Sources checked", row["summary"])
        self.assertIn("ready", self.sent[-1][0].lower())
        self.assertIn("Summary text", ov.show(1))
        self.assertIn("Full report", ov.show(1))
        self.assertIn("[done]", ov.list())

    def test_one_at_a_time_and_a_nightly_cap(self):
        gate = threading.Event()
        app, ov = self.build(research=FakeResearch(self.home, block=threading.Event()), overnight__max_per_night=2)
        for t in ("alpha topic", "beta topic", "gamma topic"):
            ov.queue(t)
        self.assertEqual(ov.tick(), 1)
        self.assertIsNone(ov.tick())                                            # first still running: don't start another
        self.research.block.set()
        self.finish(ov)
        self.assertEqual(ov.tick(), 2)
        self.finish(ov)
        self.assertIsNone(ov.tick())                                            # cap of 2 for tonight
        self.assertEqual(self.status(app, 3), "queued")
        self.clock[0] = at(2, day=11)                                           # next night
        self.assertEqual(ov.tick(), 3)
        self.finish(ov)
        self.assertEqual(self.status(app, 3), "done")

    def test_offline_night_retries_once_then_fails_with_the_reason(self):
        app, ov = self.build(research=FakeResearch(self.home, fail="offline"))
        ov.queue("needs internet")
        ov.tick()
        self.finish(ov)
        row = app.db.one("SELECT * FROM overnight WHERE id=1")
        self.assertEqual(row["status"], "queued")
        self.assertIn("will retry", row["error"])
        self.assertEqual(self.sent, [])                                         # no scary notice for the first miss
        self.clock[0] = at(2, day=11)
        ov.tick()
        self.finish(ov)
        row = app.db.one("SELECT * FROM overnight WHERE id=1")
        self.assertEqual((row["status"], row["attempts"]), ("failed", 2))
        self.assertIn("online", row["error"])
        self.assertIn("failed", self.sent[-1][0].lower())

    def test_crash_in_research_is_explained(self):
        app, ov = self.build(research=FakeResearch(self.home, fail="boom"))
        ov.queue("will crash")
        ov.tick()
        self.finish(ov)
        self.clock[0] = at(2, day=11)
        ov.tick()
        self.finish(ov)
        row = app.db.one("SELECT * FROM overnight WHERE id=1")
        self.assertEqual(row["status"], "failed")
        self.assertNotIn("Errno", row["error"])
        self.assertIn("failed", ov.show(1))

    def test_time_box_and_late_finish(self):
        app, ov = self.build(research=FakeResearch(self.home, block=threading.Event()), overnight__minutes_per_job=10)
        ov.queue("slow topic")
        ov.tick()
        self.clock[0] += 5 * 60
        self.assertIsNone(ov.tick())
        self.clock[0] += 6 * 60
        self.assertEqual(ov.tick(), "timeout")
        row = app.db.one("SELECT * FROM overnight WHERE id=1")
        self.assertEqual(row["status"], "failed")
        self.assertIn("longer than 10 minutes", row["error"])
        self.research.block.set()                                               # it eventually finished anyway: keep the work
        self.finish(ov)
        row = app.db.one("SELECT * FROM overnight WHERE id=1")
        self.assertEqual(row["status"], "done")
        self.assertIn("after the time limit", row["error"])

    def test_estop_stops_everything(self):
        app, ov = self.build()
        ov.queue("held back")
        self.estop[0] = True
        self.assertIsNone(ov.tick())
        self.assertIn("Emergency stop", ov.run_now())
        self.assertEqual(self.research.calls, [])
        self.estop[0] = False
        self.assertEqual(ov.tick(), 1)
        self.finish(ov)

    def test_run_now_outside_the_window(self):
        gate = threading.Event()                       # hold the job open so "already running" doesn't race a fast fake job
        app, ov = self.build(research=FakeResearch(self.home, block=gate))
        self.clock[0] = at(15)
        self.assertEqual(ov.run_now(), "Nothing is queued.")
        ov.queue("first topic")
        ov.queue("second topic")
        self.assertIn("Started #2", ov.run_now(2))
        self.assertIn("already running", ov.run_now())
        gate.set()
        self.finish(ov)
        self.assertEqual(self.research.calls[0][0], "second topic")
        self.assertIn("is done, not queued", ov.run_now(2))
        with self.assertRaises(ValueError):
            ov.run_now(99)


class Housekeeping(Night):
    def test_cancel(self):
        app, ov = self.build()
        ov.queue("never mind this one")
        self.assertIn("Cancelled #1", ov.cancel(1))
        self.assertIn("already cancelled", ov.cancel(1))
        self.assertIsNone(ov.tick())
        with self.assertRaises(ValueError):
            ov.cancel("abc")

    def test_cancel_while_running_discards_the_result(self):
        app, ov = self.build(research=FakeResearch(self.home, block=threading.Event()))
        ov.queue("being cancelled")
        ov.tick()
        self.assertIn("throw the result away", ov.cancel(1))
        self.research.block.set()
        self.finish(ov)
        self.assertEqual(self.status(app, 1), "cancelled")
        self.assertEqual(self.sent, [])

    def test_a_dead_pacman_does_not_leave_jobs_stuck(self):
        app, ov = self.build()
        app.db.run("INSERT INTO overnight(topic,depth,status,created,started,pid,attempts) VALUES ('orphan','normal','running',1,1,999999,1)")
        app.db.run("INSERT INTO overnight(topic,depth,status,created,started,pid,attempts) VALUES ('alive elsewhere','normal','running',1,1,?,1)", (os.getppid(),))
        ON.Overnight(app.db, app.cfg, self.research, None)
        self.assertEqual(self.status(app, 1), "queued")
        self.assertEqual(self.status(app, 2), "running")                        # another live PacMan's job is not touched

    def test_briefing_mentions_a_report_once(self):
        from pacman_ai.core import briefing
        app, ov = self.build()
        app.overnight = ov
        ov.queue("quantum sensors")
        ov.tick()
        self.finish(ov)
        said, shown = briefing.build(app)
        self.assertIn("quantum sensors", shown)
        self.assertIn("While you slept", said)
        said2, shown2 = briefing.build(app)
        self.assertNotIn("quantum sensors", shown2)
        self.assertEqual(ov.for_briefing(), [])


class Wiring(PMCase):
    def test_phrases(self):
        I = offline.intent
        self.assertEqual(I("research the best budget SDR kits overnight")["args"], {"topic": "the best budget SDR kits"})
        self.assertEqual(I("look into rust vs go tonight")["tool"], "overnight.queue")
        self.assertEqual(I("what did you find overnight")["tool"], "overnight.list")
        self.assertEqual(I("show overnight report 3")["args"], {"id": "3"})
        self.assertEqual(I("cancel overnight job 2")["tool"], "overnight.cancel")
        self.assertEqual(I("research cats")["tool"], "research.run")               # ordinary research is unchanged

    def test_tools_and_scheduler(self):
        app = self.make_app()
        for n in ("overnight.queue", "overnight.list", "overnight.show", "overnight.cancel", "overnight.run_now"):
            self.assertIsNotNone(app.registry.get(n), n)
        self.assertTrue(app.registry.get("overnight.show").untrusted)
        self.assertTrue(any(j["kind"] == "overnight" for j in app.scheduler.list()))
        app._on_overnight_job({})
        r = app.registry.call("overnight.queue", {"topic": "home lab ideas"})
        self.assertTrue(r.ok and "Queued #1" in r.output, r.output)
        self.assertIn("home lab ideas", app.registry.call("overnight.list", {}).output)

    def test_end_to_end_phrase(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        r = app.ask("research home lab ideas overnight")
        self.assertIn("Queued", r.answer)


if __name__ == "__main__":
    unittest.main()
