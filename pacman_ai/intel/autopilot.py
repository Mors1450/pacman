"""Autopilot: hand PacMan a big job ("handle my inbox") and get on with your life.

It works in the background with the normal brain and the normal safety rules, with ONE difference in how approvals work: instead of stopping
to ask you (you're not watching), every action that would need your OK is put in a CHECKPOINT list and skipped - the work carries on around
it. When it finishes you get a summary: what it did, and what is waiting for you. "show checkpoints", then "approve 2", "approve all" or
"reject 3". Only YOUR typed/spoken command can approve - the model has no tool for it, so nothing it reads (an email, a web page) can
approve its own checkpoint. An approved action still goes through the Guardian when it runs, and CRITICAL actions are never queued.

Limits: `autopilot.max_steps` (30), `autopilot.max_minutes` (20), `autopilot.max_checkpoints` (25), at most 2 runs at once."""
from __future__ import annotations

import json
import re
import threading
import time

from ..security.approvals import Approver
from ..util import redact, short

GOAL_NOTE = ("\nAUTOPILOT: you are working in the BACKGROUND while the user is away. Do the safe parts yourself. Anything that needs the user's approval "
             "(sending, deleting, paying, installing, posting...) will be queued as a checkpoint instead of running - that is expected: do NOT retry it, "
             "do NOT look for another way to do the same thing, just continue with the rest. Draft instead of sending (write drafts to a file or note). "
             "Finish with a SHORT report: what you did, what you found, and what is waiting for approval.\n")


class CheckpointApprover(Approver):
    """Never blocks. Records what would have been asked, says no, and tells the model plainly that it was queued."""

    def __init__(self, autopilot: "Autopilot", run_id: int):
        self.ap, self.run_id = autopilot, run_id
        self.last_id = 0

    def request(self, req) -> bool:
        self.last_id = self.ap._queue(self.run_id, req)
        return False

    def decline_message(self, req) -> str:
        if self.last_id <= 0:
            return "DEFERRED: that needs the user's approval and the checkpoint list is full, so it was skipped. Continue with other work."
        return (f"DEFERRED: '{req.tool}' needs the user's approval, so it was saved as checkpoint #{self.last_id} for them to approve later. "
                "This is normal - do not retry it or find a way around it. Continue with the rest of the job.")


class OneShot(Approver):
    """Approves exactly one tool call: the one the user just approved."""

    def __init__(self, tool: str):
        self.tool, self.used = tool, False

    def request(self, req) -> bool:
        if self.used or req.tool != self.tool or req.level >= 4:
            return False
        self.used = True
        return True


class Autopilot:
    def __init__(self, app, now=time.time):
        self.app, self.now = app, now
        self.db = app.db
        self._threads: dict[int, threading.Thread] = {}
        self._tasks: dict[int, int] = {}
        self._lock = threading.Lock()
        self.db.script("""CREATE TABLE IF NOT EXISTS autopilot_runs(id INTEGER PRIMARY KEY, goal TEXT, start REAL, end REAL, status TEXT, report TEXT, task_id INTEGER);
                          CREATE TABLE IF NOT EXISTS autopilot_checkpoints(id INTEGER PRIMARY KEY, run_id INTEGER, ts REAL, tool TEXT, args TEXT, summary TEXT, level INTEGER,
                                                                            reason TEXT, status TEXT DEFAULT 'pending', result TEXT);""")
        self.db.run("UPDATE autopilot_runs SET status='interrupted', end=? WHERE status='running'", (self.now(),))     # a restart killed it

    # ---- queueing (called from the approver, on the worker thread)
    def _queue(self, run_id: int, req) -> int:
        cfg = self.app.cfg
        n = self.db.one("SELECT COUNT(*) AS n FROM autopilot_checkpoints WHERE status='pending'")["n"]
        if n >= int(cfg.get("autopilot.max_checkpoints", 25)) or req.level >= 4:
            return 0
        summary = short(redact(req.summary), 300)
        same = self.db.one("SELECT id FROM autopilot_checkpoints WHERE run_id=? AND tool=? AND summary=? AND status='pending'", (run_id, req.tool, summary))
        if same:
            return same["id"]
        # the args as the registry will see them again: parse them back out of the summary is fragile, so the registry stores them on the request
        args = getattr(req, "args", None)
        return self.db.run("INSERT INTO autopilot_checkpoints(run_id,ts,tool,args,summary,level,reason) VALUES(?,?,?,?,?,?,?)",
                           (run_id, self.now(), req.tool, json.dumps(args if isinstance(args, dict) else {}, default=str), summary, req.level, short(req.reason, 200)))

    # ---- running
    def running(self) -> int:
        with self._lock:
            return sum(1 for t in self._threads.values() if t.is_alive())

    def start(self, goal: str) -> str:
        goal = (goal or "").strip()
        if len(goal) < 5:
            raise ValueError("what should I take care of?")
        if self.app.guardian.estopped:
            raise ValueError("emergency stop is active")
        if self.running() >= 2:
            raise ValueError("two autopilot jobs are already running - wait for one to finish or say 'cancel autopilot'")
        rid = self.db.run("INSERT INTO autopilot_runs(goal,start,status) VALUES(?,?,'running')", (goal[:500], self.now()))
        task = self.app.board.create("[autopilot] " + goal, "autopilot")
        self.db.run("UPDATE autopilot_runs SET task_id=? WHERE id=?", (task.id, rid))
        th = threading.Thread(target=self._work, args=(rid, goal, task), name=f"autopilot-{rid}", daemon=True)
        with self._lock:
            self._threads[rid] = th
            self._tasks[rid] = task.id
        th.start()
        return f"On it. I'll work on that in the background (job {rid}) and report back; anything that needs your OK will wait for you. Say 'autopilot status' any time."

    def _work(self, rid: int, goal: str, task) -> None:
        app = self.app
        limit = float(app.cfg.get("autopilot.max_minutes", 20)) * 60
        timer = threading.Timer(limit, lambda: app.board.cancel(task.id))
        timer.daemon = True
        timer.start()
        status, report = "done", ""
        try:
            prompt = f"{goal}\n{GOAL_NOTE}"
            res = app.orchestrator.run(prompt, approver=CheckpointApprover(self, rid), source="autopilot", use_history=False, task=task,
                                       max_steps=int(app.cfg.get("autopilot.max_steps", 30)))
            report = res.answer
            status = "done" if res.ok else ("cancelled" if app.board.cancelled(task.id) else "failed")
        except Exception as e:  # noqa: BLE001
            status, report = "failed", f"{type(e).__name__}: {e}"
        finally:
            timer.cancel()
        waiting = self.db.one("SELECT COUNT(*) AS n FROM autopilot_checkpoints WHERE run_id=? AND status='pending'", (rid,))["n"]
        self.db.run("UPDATE autopilot_runs SET end=?, status=?, report=? WHERE id=?", (self.now(), status, redact(report)[:3000], rid))
        spoken = self._spoken(goal, status, report, waiting)
        try:
            app.notifier.send("PacMan autopilot", spoken, "normal")
            app.bus.publish("autopilot_done", id=rid, status=status, waiting=waiting, text=spoken)
            if app.voice and app.cfg.get("voice.speak_replies", True):
                app.voice.speak(spoken, follow=True)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _spoken(goal: str, status: str, report: str, waiting: int) -> str:
        head = {"done": "Finished", "failed": "Couldn't finish", "cancelled": "Stopped"}.get(status, status)
        body = short(re.sub(r"\s+", " ", report or "").strip(), 260)
        tail = f" {waiting} action{'s' if waiting != 1 else ''} waiting for your OK - say 'show checkpoints'." if waiting else ""
        return f"{head}: {short(goal, 60)}. {body}{tail}".strip()

    def cancel(self, rid: int | None = None) -> str:
        with self._lock:
            ids = [rid] if rid else [i for i, t in self._threads.items() if t.is_alive()]
        n = 0
        for i in ids:
            tid = self._tasks.get(i)
            if tid and self.app.board.cancel(tid):
                n += 1
        return f"Cancelling {n} autopilot job{'s' if n != 1 else ''}." if n else "No autopilot job is running."

    # ---- looking
    def status(self) -> str:
        runs = self.db.query("SELECT * FROM autopilot_runs ORDER BY id DESC LIMIT 5")
        if not runs:
            return "Autopilot hasn't run anything yet. Try 'handle my inbox' or 'autopilot: tidy my downloads folder'."
        out = []
        for r in runs:
            mins = ((r["end"] or self.now()) - r["start"]) / 60
            out.append(f"#{r['id']} {r['status']:11} {mins:4.0f} min  {short(r['goal'], 60)}" + (f"\n    {short(r['report'], 160)}" if r["report"] and r["status"] != "running" else ""))
        w = self.db.one("SELECT COUNT(*) AS n FROM autopilot_checkpoints WHERE status='pending'")["n"]
        if w:
            out.append(f"{w} action(s) waiting for your approval: say 'show checkpoints'.")
        return "\n".join(out)

    def checkpoints(self, include_done: bool = False) -> str:
        rows = self.db.query("SELECT * FROM autopilot_checkpoints" + ("" if include_done else " WHERE status='pending'") + " ORDER BY id DESC LIMIT 25")
        if not rows:
            return "Nothing is waiting for your approval."
        lines = [f"#{r['id']} [{r['status']}] {r['tool']}: {short(r['summary'], 150)}  (why: {short(r['reason'], 80)})" for r in rows[::-1]]
        if any(r["status"] == "pending" for r in rows):
            lines.append("Say 'approve 2', 'approve all', 'reject 3' or 'reject all'.")
        return "\n".join(lines)

    # ---- deciding (only ever called from the user's own command, never from a tool the model can call)
    def approve(self, which: str) -> str:
        rows = self._pick(which)
        if isinstance(rows, str):
            return rows
        done, bad = [], []
        for r in rows:
            try:
                args = json.loads(r["args"]) if r["args"] else None
            except ValueError:
                args = None
            if not isinstance(args, dict):
                self.db.run("UPDATE autopilot_checkpoints SET status='failed', result=? WHERE id=?", ("arguments weren't saved with this checkpoint", r["id"]))
                bad.append(f"#{r['id']} couldn't be replayed - ask me to do it again directly")
                continue
            from ..ext.registry import CallContext
            res = self.app.registry.call(r["tool"], args, CallContext(approver=OneShot(r["tool"]), source="user"))
            self.db.run("UPDATE autopilot_checkpoints SET status=?, result=? WHERE id=?", ("done" if res.ok else "failed", short(redact(res.output), 400), r["id"]))
            (done if res.ok else bad).append(f"#{r['id']} {r['tool']}: {short(res.output, 80)}")
        out = []
        if done:
            out.append("Done: " + "; ".join(done))
        if bad:
            out.append("Problems: " + "; ".join(bad))
        return " ".join(out) or "Nothing to approve."

    def reject(self, which: str) -> str:
        rows = self._pick(which)
        if isinstance(rows, str):
            return rows
        for r in rows:
            self.db.run("UPDATE autopilot_checkpoints SET status='rejected' WHERE id=?", (r["id"],))
        return f"Rejected {len(rows)} action{'s' if len(rows) != 1 else ''}. Nothing was done."

    def _pick(self, which: str):
        which = (which or "").strip().lower()
        if which in ("all", "everything", "them all"):
            rows = self.db.query("SELECT * FROM autopilot_checkpoints WHERE status='pending' ORDER BY id")
            return rows or "Nothing is waiting for your approval."
        ids = [int(x) for x in re.findall(r"\d+", which)]
        if not ids:
            return "Which one? Say the number, e.g. 'approve 2', or 'approve all'."
        rows = []
        for i in ids:
            r = self.db.one("SELECT * FROM autopilot_checkpoints WHERE id=?", (i,))
            if not r:
                return f"I don't have a checkpoint #{i}."
            if r["status"] != "pending":
                return f"Checkpoint #{i} is already {r['status']}."
            rows.append(r)
        return rows

    DECIDE = re.compile(r"(?i)^(?:please )?(approve|accept|go ahead with|do|reject|decline|deny|skip|cancel)\s+(?:checkpoints?\s+|action\s+|number\s+|#\s*)?((?:\d+(?:\s*(?:,|and|&)\s*\d+)*)|all(?: of them)?|everything)\s*(?:please)?$")

    def command(self, text: str) -> str | None:
        """Handle 'approve 2' / 'reject all'. Returns None if the text isn't one. Called only for the user's own input."""
        m = self.DECIDE.match((text or "").strip().rstrip(".!"))
        if not m:
            return None
        verb, which = m.group(1).lower(), m.group(2).lower()
        which = "all" if which.startswith(("all", "every")) else which
        if verb in ("do", "cancel", "skip") and which == "all":
            return None                                   # "cancel all" etc. mean other things elsewhere
        if self.db.one("SELECT COUNT(*) AS n FROM autopilot_checkpoints WHERE status='pending'")["n"] == 0 and verb in ("do", "cancel"):
            return None
        return self.approve(which) if verb in ("approve", "accept", "go ahead with", "do") else self.reject(which)
