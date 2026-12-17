"""Durable background work queue.

Jobs run while PakMan is open, even when its window is minimized. Queued jobs survive a
restart; jobs that were already running are marked interrupted and are NEVER replayed
automatically because they may have performed side effects. Every tool still passes
through the normal orchestrator, Guardian, approval broker and audit path.
"""
from __future__ import annotations

import itertools
import threading
import time
from concurrent.futures import ThreadPoolExecutor


class BackgroundRunner:
    def __init__(self, orchestrator, board, bus, approver, workers: int = 3, db=None):
        self.orch, self.board, self.bus, self.approver = orchestrator, board, bus, approver
        self.db = db
        if hasattr(bus, "subscribe"):
            bus.subscribe(self._on_event)        # Emergency Stop also cancels work that hasn't started yet
        self.pool = ThreadPoolExecutor(max_workers=max(1, min(int(workers), 5)), thread_name_prefix="pacman-bg")
        self._ids = itertools.count(1)
        self.jobs: dict[int, dict] = {}
        self._futures = {}
        self._lock = threading.RLock()
        if self.db is not None:
            self.db.script("""
                CREATE TABLE IF NOT EXISTS background_jobs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    prompt TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'background',
                    task_id INTEGER,
                    status TEXT NOT NULL DEFAULT 'queued',
                    result TEXT NOT NULL DEFAULT '',
                    created REAL NOT NULL,
                    started REAL,
                    ended REAL
                );
                CREATE INDEX IF NOT EXISTS background_jobs_status ON background_jobs(status, id);
            """)
            # A running job may have completed an external action just before a crash.
            # Preserve it for review; never replay it on startup.
            self.db.run(
                "UPDATE background_jobs SET status='interrupted', ended=? WHERE status='running'",
                (time.time(),),
            )
            # Queued jobs are resumed by start_services(), after the full app is initialized.

    def _save(self, bid: int, **fields) -> None:
        if self.db is None:
            return
        allowed = {"task_id", "status", "result", "started", "ended"}
        values = {key: value for key, value in fields.items() if key in allowed}
        if not values:
            return
        self.db.run(
            "UPDATE background_jobs SET " + ", ".join(f"{key}=?" for key in values) + " WHERE id=?",
            (*values.values(), int(bid)),
        )

    def _restore_queued(self, row: dict) -> None:
        bid = int(row["id"])
        task = self.board.create(str(row["prompt"]), str(row.get("source") or "background"))
        job = {"id": bid, "prompt": str(row["prompt"]), "source": str(row.get("source") or "background"),
               "task_id": task.id, "status": "queued", "result": ""}
        with self._lock:
            self.jobs[bid] = job
        self._save(bid, task_id=task.id)
        self._submit(job, task)

    def resume_queued(self) -> int:
        """Resume only jobs that never entered execution; interrupted jobs require review."""
        if self.db is None:
            return 0
        with self._lock:
            already_loaded = set(self.jobs)
        rows = self.db.query("SELECT * FROM background_jobs WHERE status='queued' ORDER BY id")
        resumed = 0
        for row in rows:
            bid = int(row["id"])
            if bid in already_loaded:
                continue
            self._restore_queued(row)
            already_loaded.add(bid)
            resumed += 1
        return resumed

    def start(self, prompt: str, source: str = "background") -> int:
        prompt = str(prompt or "").strip()
        if not prompt:
            raise ValueError("background task prompt cannot be empty")
        task = self.board.create(prompt, source)
        created = time.time()
        if self.db is not None:
            bid = int(self.db.run(
                "INSERT INTO background_jobs(prompt,source,task_id,status,created) VALUES(?,?,?,'queued',?)",
                (prompt[:4000], str(source)[:80], task.id, created),
            ))
        else:
            bid = next(self._ids)
        job = {"id": bid, "prompt": prompt[:4000], "source": str(source)[:80],
               "task_id": task.id, "status": "queued", "result": ""}
        with self._lock:
            self.jobs[bid] = job
        self._submit(job, task)
        return bid

    def _submit(self, job: dict, task) -> None:
        bid = int(job["id"])
        future = self.pool.submit(self._work, job, task)
        with self._lock:
            self._futures[bid] = future
        future.add_done_callback(lambda finished: self._forget_future(bid, finished))

    def _forget_future(self, bid: int, future) -> None:
        with self._lock:
            if self._futures.get(bid) is future:
                self._futures.pop(bid, None)

    def _finish_task(self, task_id: int, status: str, result: str) -> None:
        """Avoid publishing a second completion when the orchestrator already closed the board task."""
        getter = getattr(self.board, "get", None)
        current = getter(task_id) if callable(getter) else None
        if current is None or getattr(current, "status", "") in {"running", "waiting"}:
            self.board.finish(task_id, status, result)

    def _work(self, job: dict, task) -> None:
        bid, prompt, source = int(job["id"]), job["prompt"], job["source"]
        started = time.time()
        with self._lock:
            if job.get("status") != "queued":
                return
            job["status"] = "running"
            self._save(bid, status="running", started=started)
        try:
            result = self.orch.run(prompt, approver=self.approver, source=source, use_history=False, task=task)
            status = "cancelled" if self.board.cancelled(task.id) else ("done" if result.ok else "failed")
            answer = str(result.answer or "")
        except Exception as exc:  # noqa: BLE001
            status, answer = "failed", f"{type(exc).__name__}: {exc}"
        with self._lock:
            job["status"], job["result"] = status, answer[:20000]
            self._save(bid, status=status, result=answer[:20000], ended=time.time())
            self._futures.pop(bid, None)
        self._finish_task(task.id, status, answer)
        self.bus.publish("background_done", id=bid, status=status, prompt=prompt[:80], result=answer[:300])

    def list(self) -> list[dict]:
        if self.db is not None:
            return self.db.query("SELECT id,prompt,source,task_id,status,result,created,started,ended "
                                 "FROM background_jobs ORDER BY id DESC LIMIT 30")
        with self._lock:
            return [dict(job) for job in sorted(self.jobs.values(), key=lambda item: item["id"])[-30:]]

    def review(self, bid: int, action: str) -> int | None:
        """The user's decision on a job that was interrupted (Pakman closed or crashed while it ran) or failed/cancelled:
        'rerun' starts it again as a NEW job (only ever on this explicit click - never automatically, it may have half-finished);
        'dismiss' files it away. Returns the new job id for a rerun."""
        if self.db is None:
            raise ValueError("background jobs aren't stored on this setup")
        row = self.db.one("SELECT * FROM background_jobs WHERE id=?", (int(bid),))
        if not row:
            raise ValueError("that background job is gone")
        if row["status"] not in ("interrupted", "failed", "cancelled"):
            raise ValueError(f"that job is {row['status']}; only stopped or failed jobs can be reviewed")
        if action == "dismiss":
            self.db.run("UPDATE background_jobs SET status='dismissed' WHERE id=?", (int(bid),))
            return None
        if action == "rerun":
            self.db.run("UPDATE background_jobs SET status='rerun' WHERE id=?", (int(bid),))
            return self.start(str(row["prompt"]), source=str(row["source"] or "user"))
        raise ValueError("choose rerun or dismiss")

    def _on_event(self, ev: dict) -> None:
        if ev.get("kind") == "estop":
            self.cancel_queued("Emergency Stop")

    def cancel_queued(self, why: str = "Emergency Stop") -> int:
        """Cancel every job that hasn't started, in memory AND in the database, so neither Resume nor the next start runs
        work the user stopped. Running jobs are stopped by the orchestrator's own cancellation."""
        note = f"Cancelled by {why} before it started."
        done = []
        with self._lock:
            for bid, job in list(self.jobs.items()):
                if job.get("status") != "queued":
                    continue
                fut = self._futures.get(bid)
                if fut is not None:
                    fut.cancel()
                self.board.cancel(job["task_id"])
                job["status"], job["result"] = "cancelled", note
                self._save(bid, status="cancelled", result=note, ended=time.time())
                done.append(job["task_id"])
            if self.db is not None:                               # queued rows not loaded yet (before resume_queued)
                self.db.run("UPDATE background_jobs SET status='cancelled', result=?, ended=? WHERE status='queued'", (note, time.time()))
        for task_id in done:
            self._finish_task(task_id, "cancelled", note)
        return len(done)

    def cancel(self, bid: int) -> bool:
        with self._lock:
            job = self.jobs.get(int(bid))
            if not job:
                return False
            accepted = self.board.cancel(job["task_id"])
            future = self._futures.get(int(bid))
            if accepted and future and future.cancel():
                job["status"] = "cancelled"
                self._save(int(bid), status="cancelled", ended=time.time())
                self._finish_task(job["task_id"], "cancelled", "Cancelled before execution.")
            return accepted

    def shutdown(self) -> None:
        # Queued futures remain queued in SQLite and are safe to resume next launch.
        # Running work is marked interrupted by the next process, never replayed.
        self.pool.shutdown(wait=False, cancel_futures=True)
