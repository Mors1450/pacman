"""Durable background queue recovery tests."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from pacman_ai.automation.background import BackgroundRunner
from pacman_ai.db import Database


class Bus:
    def publish(self, *args, **kwargs):
        pass


class Board:
    def __init__(self):
        self.next_id = 1
        self.tasks = {}

    def create(self, title, source):
        task = SimpleNamespace(id=self.next_id, cancel_event=False)
        self.next_id += 1
        self.tasks[task.id] = task
        return task

    def cancelled(self, task_id):
        return False

    def finish(self, task_id, status, result=""):
        pass

    def cancel(self, task_id):
        return False


class Orchestrator:
    def run(self, prompt, **kwargs):
        return SimpleNamespace(ok=True, answer="verified test result")


class BackgroundQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "pakman.db")
        self.board = Board()
        self.bus = Bus()
        self.orch = Orchestrator()
        # The production app constructs BackgroundRunner during startup, which owns
        # creation of its durable queue table. Seed that schema before inserting rows
        # that simulate a previous process having persisted work.
        schema = BackgroundRunner(self.orch, self.board, self.bus, None, db=self.db)
        schema.shutdown()

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def wait_for(self, runner, job_id, expected, timeout=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            row = next((item for item in runner.list() if item["id"] == job_id), None)
            if row and row["status"] == expected:
                return row
            time.sleep(0.01)
        self.fail(f"job {job_id} did not reach {expected}")

    def test_completed_job_is_persisted(self):
        runner = BackgroundRunner(self.orch, self.board, self.bus, None, db=self.db)
        job_id = runner.start("run a harmless test", source="test")
        row = self.wait_for(runner, job_id, "done")
        self.assertEqual(row["result"], "verified test result")
        runner.shutdown()

    def test_queued_jobs_resume_only_after_app_startup(self):
        self.db.run(
            "INSERT INTO background_jobs(prompt,source,status,created) VALUES(?,?,?,?)",
            ("resume queued test", "test", "queued", time.time()),
        )
        runner = BackgroundRunner(self.orch, self.board, self.bus, None, db=self.db)
        self.assertEqual(next(x for x in runner.list() if x["id"] == 1)["status"], "queued")
        self.assertEqual(runner.resume_queued(), 1)
        row = self.wait_for(runner, 1, "done")
        self.assertEqual(row["result"], "verified test result")
        runner.shutdown()

    def test_interrupted_running_job_is_not_replayed(self):
        self.db.run(
            "INSERT INTO background_jobs(prompt,source,status,created) VALUES(?,?,?,?)",
            ("possibly performed an action", "test", "running", time.time()),
        )
        runner = BackgroundRunner(self.orch, self.board, self.bus, None, db=self.db)
        row = next(x for x in runner.list() if x["id"] == 1)
        self.assertEqual(row["status"], "interrupted")
        self.assertEqual(runner.resume_queued(), 0)
        self.assertEqual(next(x for x in runner.list() if x["id"] == 1)["status"], "interrupted")
        runner.shutdown()

    def test_emergency_stop_cancels_work_that_has_not_started(self):
        import threading
        gate, ran = threading.Event(), []

        class Blocking:
            def run(self, prompt, **kwargs):
                ran.append(prompt)
                if prompt == "first":
                    gate.wait(5)
                return SimpleNamespace(ok=True, answer="ok")

        class SubBus(Bus):
            def __init__(self):
                self.subs = []

            def subscribe(self, fn):
                self.subs.append(fn)

            def publish(self, kind, **kw):
                for fn in self.subs:
                    fn({"kind": kind, **kw})

        bus = SubBus()
        self.db.run("INSERT INTO background_jobs(prompt,source,status,created) VALUES(?,?,?,?)",
                    ("left over from last time", "test", "queued", time.time()))      # never loaded into this run yet
        runner = BackgroundRunner(Blocking(), self.board, bus, None, workers=1, db=self.db)
        first = runner.start("first", source="test")
        second = runner.start("second", source="test")                                 # waits behind "first"
        self.wait_for(runner, first, "running")
        bus.publish("estop", reason="test")
        gate.set()
        self.wait_for(runner, first, "done")
        time.sleep(0.2)
        rows = {r["id"]: r for r in runner.list()}
        self.assertEqual(rows[second]["status"], "cancelled")
        self.assertIn("Emergency Stop", rows[second]["result"])
        self.assertEqual(rows[1]["status"], "cancelled")                               # and it won't come back on the next start
        self.assertEqual(runner.resume_queued(), 0)
        self.assertEqual(ran, ["first"])                                               # "second" never ran
        runner.shutdown()

    def test_interrupted_job_runs_again_only_when_the_user_says_so(self):
        self.db.run("INSERT INTO background_jobs(prompt,source,status,created) VALUES(?,?,?,?)",
                    ("half done thing", "user", "running", time.time()))
        runner = BackgroundRunner(self.orch, self.board, self.bus, None, db=self.db)
        self.assertEqual(runner.resume_queued(), 0)                              # never on its own
        with self.assertRaises(ValueError):
            runner.review(1, "launch")
        new = runner.review(1, "rerun")                                           # the user's click
        self.assertNotEqual(new, 1)
        self.wait_for(runner, new, "done")
        self.assertEqual(next(x for x in runner.list() if x["id"] == 1)["status"], "rerun")
        with self.assertRaises(ValueError):
            runner.review(1, "rerun")                                             # can't run the same review twice
        with self.assertRaises(ValueError):
            runner.review(new, "dismiss")                                         # a finished job isn't up for review
        runner.shutdown()


if __name__ == "__main__":
    unittest.main()
