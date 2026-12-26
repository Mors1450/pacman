"""Background worker after quit (blueprint 197). Unit tests drive the loop with fakes (labelled); RealWindowsWorker starts the
real headless worker process, which runs a due reminder from the real scheduler and then exits on its own."""
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.winapp import worker as W


class Lock:
    def __init__(self, free=True):
        self.free, self.closed = free, 0

    def __call__(self, path):
        return self if self.free else None

    def close(self):
        self.closed += 1


class FakeDB:
    def __init__(self, jobs=(), queued=()):
        self.jobs, self.queued = list(jobs), list(queued)

    def query(self, sql, args=()):
        if "FROM jobs" in sql:
            kinds, limit = args[:-1], args[-1]
            return [j for j in self.jobs if j["kind"] in kinds and j["next_run"] <= limit and j.get("enabled", 1)]
        return [q for q in self.queued]


def fake_app(db, estop=False, cfg=None):                        # MOCK app: just what the worker touches
    log = []
    app = types.SimpleNamespace(db=db, cfg=types.SimpleNamespace(get=lambda k, d=None: (cfg or {}).get(k, d)),
                                guardian=types.SimpleNamespace(estopped=estop), audit=types.SimpleNamespace(log=lambda k, **kw: log.append((k, kw))),
                                automation=types.SimpleNamespace(start=lambda: True, stop=lambda: log.append(("auto_stop", {}))),
                                events=types.SimpleNamespace(start=lambda: None, stop=lambda: None),
                                background=types.SimpleNamespace(resume_queued=lambda: 0, jobs={}))
    app.log = log
    return app


class Loop(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.t = [1000.0]

    def clock(self):
        return self.t[0]

    def sleep(self, s):
        self.t[0] += s

    def test_runs_until_nothing_is_due(self):
        db = FakeDB([{"id": 1, "name": "call mum", "kind": "reminder", "next_run": 1030.0}])
        app = fake_app(db)
        def sleep(s):
            self.t[0] += s
            if self.t[0] > 1040:
                db.jobs[0]["enabled"] = 0                       # the scheduler fired it (one-shot jobs disable themselves)
        reason = W.Worker(self.home, lambda: app, lock=Lock(), clock=self.clock, sleep=sleep).run()
        self.assertEqual(reason, "nothing left to do")
        kinds = [k for k, _ in app.log]
        self.assertEqual(kinds[0], "worker_started")
        self.assertIn("auto_stop", kinds)
        self.assertEqual(app.log[-1], ("worker_stopped", {"reason": "nothing left to do", "minutes": 0.8}))
        st = json.loads((self.home / "worker.json").read_text())
        self.assertEqual(st["status"], "stopped")

    def test_housekeeping_jobs_dont_keep_it_alive(self):
        db = FakeDB([{"id": 2, "name": "index", "kind": "index", "next_run": 1001.0}])
        self.assertEqual(W.Worker(self.home, lambda: fake_app(db), lock=Lock(), clock=self.clock, sleep=self.sleep).run(),
                         "nothing left to do")

    def test_stop_reasons(self):
        due = FakeDB([{"id": 1, "name": "x", "kind": "prompt", "next_run": 1000.0}])
        self.assertEqual(W.Worker(self.home, lambda: fake_app(due, estop=True), lock=Lock(), clock=self.clock, sleep=self.sleep).run(),
                         "Emergency Stop")
        (self.home / "worker.stop").write_text("old")                   # a stale stop file from earlier is cleared at start
        app = fake_app(due)

        def sleep(s):
            self.t[0] += s
            (self.home / "worker.stop").write_text("now")
        self.assertEqual(W.Worker(self.home, lambda: app, lock=Lock(), clock=self.clock, sleep=sleep).run(),
                         "Pakman was opened and took over")
        self.assertEqual(W.Worker(self.home, lambda: fake_app(due, cfg={"app.worker_max_hours": 0.01}), lock=Lock(),
                                  clock=self.clock, sleep=self.sleep).run(), "the 0.01-hour limit")
        self.assertEqual(W.Worker(self.home, lambda: self.fail("built an app"), lock=Lock(free=False)).run(),
                         "another worker is already running")

    def test_should_start_is_opt_in(self):
        due = FakeDB([{"id": 1, "name": "x", "kind": "reminder", "next_run": 1100.0}])
        self.assertFalse(W.should_start(fake_app(due), now=1000))
        self.assertTrue(W.should_start(fake_app(due, cfg={"app.worker_after_quit": True}), now=1000))
        self.assertFalse(W.should_start(fake_app(FakeDB(), cfg={"app.worker_after_quit": True}), now=1000))
        self.assertTrue(W.should_start(fake_app(FakeDB(queued=[{"id": 4, "name": "q", "status": "queued"}]),
                                                cfg={"app.worker_after_quit": True}), now=1000))
        far = FakeDB([{"id": 1, "name": "x", "kind": "reminder", "next_run": 1000 + 3 * 3600}])
        self.assertFalse(W.should_start(fake_app(far, cfg={"app.worker_after_quit": True}), now=1000))

    def test_approvals_are_refused_and_audited(self):
        app = fake_app(FakeDB())
        app.broker = types.SimpleNamespace(request=lambda r: True)
        W.refuse_approvals(app)
        self.assertFalse(app.broker.request(types.SimpleNamespace(tool="fs.delete", summary="delete C:\\x")))
        self.assertEqual(app.log[-1][0], "worker_approval_refused")

    def test_hand_over(self):
        self.assertTrue(W.hand_over(self.home, lock=Lock()))
        state = {"n": 0}

        def lock(path):
            state["n"] += 1
            return Lock() if state["n"] > 2 else None              # the worker lets go after the stop request
        self.assertTrue(W.hand_over(self.home, lock=lock, sleep=lambda s: None))
        self.assertTrue((self.home / "worker.stop").exists())
        self.assertFalse(W.hand_over(self.home, lock=Lock(free=False), wait=0.01, sleep=lambda s: time.sleep(0.005)))

    def test_spawn_and_command(self):
        seen = {}
        W.spawn(lambda argv, **kw: seen.update(argv=argv, **kw) or types.SimpleNamespace(pid=77))
        self.assertEqual(seen["argv"][-1], "--pm-worker")
        self.assertIs(seen["stdin"], subprocess.DEVNULL)
        if os.name == "nt":
            self.assertTrue(seen["creationflags"] & subprocess.DETACHED_PROCESS)
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertEqual(W.command(), [sys.executable, "--pm-worker"])

    def test_launcher_entry(self):
        from pacman_ai.winapp import launcher
        with mock.patch.object(W, "main", return_value=0) as m:
            self.assertEqual(launcher.main(["--pm-worker"]), 0)
            m.assert_called_once()


class RealApp(PMCase):
    def test_due_soon_on_real_tables(self):
        app = self.make_app()
        now = time.time()
        app.scheduler.add("drink water", "reminder", f"at:{now + 60}", {"text": "drink water"})
        app.scheduler.add("tidy", "index", f"at:{now + 60}", {})
        rows = W.due_soon(app.db, now, 600)
        self.assertEqual([(r["kind"], r["source"]) for r in rows], [("reminder", "schedule")])
        self.assertEqual(W.due_soon(app.db, now, 10), [])


@unittest.skipUnless(os.name == "nt", "the real headless worker process, cross-process locks and the Windows scheduler")
class RealWindowsWorker(PMCase):
    def test_worker_process_runs_a_due_reminder_then_exits(self):
        app = self.make_app()
        jid = app.scheduler.add("pakman worker test", "reminder", f"at:{time.time() + 3}", {"text": "pakman worker test"})
        app.db.close() if hasattr(app.db, "close") else None
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, PACMAN_HOME=self.home, PYTHONPATH=str(root))
        p = subprocess.Popen([sys.executable, "-m", "pacman_ai.winapp.launcher", "--pm-worker"], cwd=str(root), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            out, _ = p.communicate(timeout=180)
        except subprocess.TimeoutExpired:
            p.kill()
            out = p.communicate()[0]
            self.fail("the worker didn't stop by itself:\n" + out[-2000:])
        st = json.loads((Path(self.home) / "worker.json").read_text(encoding="utf-8"))
        print(f"\nREAL WORKER: exit {p.returncode}, {st}")
        self.assertEqual(p.returncode, 0, out[-2000:])
        self.assertEqual(st["reason"], "nothing left to do")
        app2 = self.make_app()
        row = app2.db.one("SELECT runs, enabled, last_status FROM jobs WHERE id=?", (jid,))
        self.assertEqual((row["runs"], row["enabled"]), (1, 0), row)          # fired once, by the worker
        self.assertEqual(row["last_status"], "ok")


if __name__ == "__main__":
    unittest.main()
