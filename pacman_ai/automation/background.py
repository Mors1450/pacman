"""Background tasks: PacMan works on requests while you do other things. They appear in the live task display
and can be cancelled. Anything needing approval is routed to the approval broker (dashboard / CLI / API)."""
from __future__ import annotations

import itertools
import threading
from concurrent.futures import ThreadPoolExecutor


class BackgroundRunner:
    def __init__(self, orchestrator, board, bus, approver, workers: int = 3):
        self.orch, self.board, self.bus, self.approver = orchestrator, board, bus, approver
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="pacman-bg")
        self._ids = itertools.count(1)
        self.jobs: dict[int, dict] = {}
        self._lock = threading.Lock()

    def start(self, prompt: str, source: str = "background") -> int:
        bid = next(self._ids)
        task = self.board.create(prompt, source)
        job = {"id": bid, "prompt": prompt, "task_id": task.id, "status": "running", "result": ""}
        with self._lock:
            self.jobs[bid] = job

        def work():
            try:
                res = self.orch.run(prompt, approver=self.approver, source=source, use_history=False, task=task)
                job["status"], job["result"] = ("done" if res.ok else "failed"), res.answer
            except Exception as e:  # noqa: BLE001
                job["status"], job["result"] = "failed", f"{type(e).__name__}: {e}"
                self.board.finish(task.id, "failed", job["result"])
            self.bus.publish("background_done", id=bid, status=job["status"], prompt=prompt[:80], result=job["result"][:300])

        self.pool.submit(work)
        return bid

    def list(self) -> list[dict]:
        with self._lock:
            return list(self.jobs.values())[-30:]

    def cancel(self, bid: int) -> bool:
        job = self.jobs.get(bid)
        return bool(job and self.board.cancel(job["task_id"]))

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)
