"""Detailed, local-only task telemetry tests."""
import json

from base import PMCase


class TraceTelemetryTests(PMCase):
    def test_records_success_failure_provider_and_tool_steps(self):
        app = self.make_app()
        app.cfg.set("learning.record_execution_details", True)
        run_id = app.traces.record_run(
            "task-123", "user", "open the project", "Opened the project", True, "ollama", model="qwen3:8b",
            agent="computer_operator", complexity="medium", domain="desktop", elapsed=2.5, model_calls=1,
            steps=[
                {"tool": "app.open", "ok": True, "summary": "Opened editor", "args": {"name": "editor"}, "elapsed": 0.4},
                {"tool": "screen.read", "ok": False, "summary": "Could not read screen", "args": {}, "elapsed": 0.2},
                {"tool": "browser.page", "ok": True, "summary": "private page content", "args": {}, "untrusted": True, "elapsed": 0.3},
            ])
        self.assertIsNotNone(run_id)
        run = app.db.one("SELECT * FROM trace_runs WHERE id=?", (run_id,))
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["provider"], "ollama")
        self.assertEqual(run["model"], "qwen3:8b")
        self.assertEqual(run["step_count"], 3)
        steps = app.db.query("SELECT * FROM trace_steps WHERE run_id=? ORDER BY step_index", (run_id,))
        self.assertEqual([s["tool"] for s in steps], ["app.open", "screen.read", "browser.page"])
        self.assertEqual(steps[0]["ok"], 1)
        self.assertEqual(steps[1]["ok"], 0)
        self.assertEqual(steps[2]["result"], "")
        self.assertEqual(steps[2]["untrusted"], 1)
        # Argument names/types are useful; potentially sensitive values are never persisted.
        self.assertEqual(json.loads(steps[0]["args"]), {"name": "str"})
        self.assertNotIn("editor", steps[0]["args"])

        failed_id = app.traces.record_run("task-124", "desktop", "change setting", "Action failed", False, "gemini",
                                          elapsed=4.0, steps=[])
        failed = app.db.one("SELECT status FROM trace_runs WHERE id=?", (failed_id,))
        self.assertEqual(failed["status"], "failed")
        report = app.traces.run_report()
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["completed"], 1)
        self.assertEqual(report["failed"], 1)

    def test_clear_removes_training_and_detailed_trace_history(self):
        app = self.make_app()
        app.cfg.set("learning.record_execution_details", True)
        app.traces.record_run("task-clear", "user", "request", "answer", True, "ollama",
                              steps=[{"tool": "system.time", "ok": True, "summary": "12:00"}])
        app.traces.record("user", "request", "system", [{"role": "user", "content": "request"}],
                          [{"tool": "system.time", "ok": True}], True)
        app.traces.clear()
        self.assertEqual(app.db.one("SELECT COUNT(*) AS n FROM trace_runs")["n"], 0)
        self.assertEqual(app.db.one("SELECT COUNT(*) AS n FROM trace_steps")["n"], 0)
        self.assertEqual(app.db.one("SELECT COUNT(*) AS n FROM traces")["n"], 0)

    def test_detailed_capture_is_disabled_by_default(self):
        app = self.make_app()
        self.assertFalse(app.cfg.get("learning.record_execution_details", False))
        result = app.traces.record_run("task-default", "user", "private request", "answer", True, "ollama")
        self.assertIsNone(result)
        self.assertEqual(app.db.one("SELECT COUNT(*) AS n FROM trace_runs")["n"], 0)

    def test_trace_opt_out_prevents_detailed_capture(self):
        app = self.make_app()
        app.cfg.set("learning.record_execution_details", False)
        result = app.traces.record_run("task-125", "user", "private request", "answer", False, "cloud")
        self.assertIsNone(result)
        self.assertEqual(app.db.one("SELECT COUNT(*) AS n FROM trace_runs")["n"], 0)
        self.assertEqual(app.db.one("SELECT COUNT(*) AS n FROM trace_steps")["n"], 0)

    def test_existing_trace_database_migrates_model_column(self):
        from pacman_ai.db import Database
        from pacman_ai.intel.traces import Traces

        class Cfg:
            def get(self, key, default=None):
                return default

        db = Database(":memory:")
        self.addCleanup(db.close)
        db.script("""CREATE TABLE trace_runs(
            id INTEGER PRIMARY KEY, ts REAL NOT NULL, task_id TEXT, source TEXT, prompt TEXT, answer TEXT,
            status TEXT, provider TEXT, agent TEXT, complexity TEXT, domain TEXT, elapsed REAL,
            model_calls INTEGER DEFAULT 0, step_count INTEGER DEFAULT 0
        );""")
        Traces(db, Cfg())
        columns = {r["name"] for r in db.query("PRAGMA table_info(trace_runs)")}
        self.assertIn("model", columns)
