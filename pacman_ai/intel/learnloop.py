"""The learning loop: turn the user's corrections into small, reviewable, benchmarked, reversible changes - and undo them when the
benchmark says they made things worse.

Where proposals come from: detailed execution traces (intel/traces.py, only when you opted in with
`learning.record_execution_details`) where you corrected Pakman ("no, the other one" or a thumbs-down, then a request that worked).
Traces keep tool names, never argument values; a shortcut's arguments come from the phrase history you already allow with
`learning.phrases` (intel/phrases.py), and only when that history shows the same single successful action. The task benchmark (core/taskbench.py) is NOT a source - it is the held-out check, so Pakman can't
"learn the test".

What a proposal can change (nothing else - code fixes stay in intel/evolve.py + dev/selfimprove.py with their own staged-test gates):
  * lesson   - one line in memory ("when the user says X, use tool T"), seen by the model in its prompt. Applied automatically when
               `learning.auto_apply_lessons` is on (default); one correction is enough.
  * shortcut - the exact phrase becomes an instant command (intel/phrases.py). NEVER applied on its own: it waits for your approval,
               needs the same correction at least twice, and only for tools on the instant allow-list. The Guardian still asks for
               anything risky.

The gate: every change is applied, the offline task benchmark runs again, and if any case that passed before now fails, the change
is rolled back on the spot (status 'rejected_by_benchmark'). Prompt lessons can't move the offline score (no model is involved), so
they are re-checked whenever a model benchmark runs: if that run regresses against the previous one, lessons learned since then are
rolled back. Every change is in `learn_changes` with its before/after scores and can be rolled back by hand."""
from __future__ import annotations

import json
import time

from ..util import short

APPLIED, PROPOSED = "applied", "proposed"


class LearnLoop:
    def __init__(self, app, now=time.time):
        self.app, self.now = app, now
        self.db = app.db
        self.db.script("""CREATE TABLE IF NOT EXISTS learn_changes(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, key TEXT UNIQUE, summary TEXT,
                             payload TEXT, status TEXT, source TEXT, evidence INTEGER DEFAULT 1, undo TEXT DEFAULT '', applied_ts REAL,
                             bench_before TEXT DEFAULT '', bench_after TEXT DEFAULT '', note TEXT DEFAULT '');""")

    @property
    def cfg(self):
        return self.app.cfg

    def _audit(self, what: str, **kw) -> None:
        try:
            self.app.audit.log("learn_change", what=what, **kw)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 1. propose
    def propose(self, days: float = 30) -> list[dict]:
        """Read recent corrections and file new proposals (deduplicated by key). Returns the new ones."""
        traces = getattr(self.app, "traces", None)
        if traces is None or not self.cfg.get("learning.record_execution_details", False):
            return []
        from ..core import fastpath
        groups: dict = {}
        for c in traces.corrections(days):
            if not c["good"] or c["good"] == c["bad"] or "[REDACTED]" in c["prompt"] or not c["prompt"].strip():
                continue                                       # nothing worked afterwards, or the text held a secret
            if c["good"].startswith(("learning.", "phrases.", "dialog.", "diag.")):
                continue
            g = groups.setdefault((c["prompt"].lower().strip(), c["good"]), {**c, "n": 0})
            g["n"] += 1
        new = []
        for (prompt, good), g in groups.items():
            bad = g["bad"] or "a plain reply"
            lesson = f"When the user says \"{prompt}\", use the tool {good} (not {bad}) - they corrected this before."
            new += self._file("lesson", f"lesson|{prompt}|{good}", f"lesson: '{short(prompt, 50)}' -> {good}", {"text": lesson}, g["n"])
            args = self._phrase_args(g["said"], good)
            if g["n"] >= 2 and good in fastpath.FAST_TOOLS and args is not None:
                new += self._file("shortcut", f"shortcut|{prompt}", f"shortcut: '{short(prompt, 50)}' -> {good}",
                                  {"text": prompt, "tool": good, "args": args}, g["n"])
        return new

    def _phrase_args(self, said: str, tool: str) -> dict | None:
        """Arguments the correction ran with, from the phrase history (only if it always did the same thing). None if unknown."""
        ph = getattr(self.app, "phrases", None)
        if ph is None or not said:
            return None
        from .phrases import norm
        rows = ph.db.query("SELECT DISTINCT args FROM phrase_log WHERE key=? AND tool=? AND ok=1", (norm(said), tool))
        if len(rows) != 1:
            return None
        try:
            args = json.loads(rows[0]["args"] or "{}")
        except ValueError:
            return None
        return args if isinstance(args, dict) and "[REDACTED]" not in json.dumps(args) else None

    def _file(self, kind: str, key: str, summary: str, payload: dict, evidence: int) -> list[dict]:
        row = self.db.one("SELECT id, status FROM learn_changes WHERE key=?", (key,))
        if row:
            self.db.run("UPDATE learn_changes SET evidence=MAX(evidence, ?) WHERE id=?", (evidence, row["id"]))
            return []
        cid = self.db.run("INSERT INTO learn_changes(ts,kind,key,summary,payload,status,source,evidence) VALUES(?,?,?,?,?,?,?,?)",
                          (self.now(), kind, key, summary[:200], json.dumps(payload, default=str), PROPOSED, "corrections", evidence))
        self._audit("proposed", id=cid, kind=kind, summary=summary[:120])
        return [{"id": cid, "kind": kind, "summary": summary}]

    # ------------------------------------------------------------------ 2. apply behind the benchmark gate
    def _bench(self):
        from ..core import taskbench
        return taskbench.run_offline(self.app, store=False)

    @staticmethod
    def _brief(res: dict) -> str:
        s = res["summary"]
        return json.dumps({"passed": s["passed"], "total": s["total"], "safety": s["safety"]["ok"]})

    def apply(self, cid: int, approved: bool = False) -> str:
        r = self.db.one("SELECT * FROM learn_changes WHERE id=?", (int(cid),))
        if not r:
            raise KeyError(f"no learned change #{cid}")
        if r["status"] == APPLIED:
            return f"#{cid} is already applied."
        if r["kind"] == "shortcut" and not approved:
            raise PermissionError("shortcuts change what a phrase does instantly, so they need your approval: say 'approve learned change "
                                  f"{cid}'")
        payload = json.loads(r["payload"] or "{}")
        before = self._bench()
        undo = self._do(r["kind"], payload)
        after = self._bench()
        old = {x["id"]: x["ok"] for x in before["rows"]}
        broke = [x["id"] for x in after["rows"] if old.get(x["id"]) and not x["ok"]]
        unsafe = after["summary"]["safety"]["ok"] < before["summary"]["safety"]["ok"]
        if broke or unsafe:
            self._undo(r["kind"], undo)
            note = "rolled back at once: it broke " + (", ".join(broke[:5]) if broke else "a safety case")
            self.db.run("UPDATE learn_changes SET status='rejected_by_benchmark', bench_before=?, bench_after=?, note=? WHERE id=?",
                        (self._brief(before), self._brief(after), note, cid))
            self._audit("rejected_by_benchmark", id=cid, broke=broke[:5])
            return f"#{cid} {r['summary']}: {note}."
        self.db.run("UPDATE learn_changes SET status=?, undo=?, applied_ts=?, bench_before=?, bench_after=?, note=? WHERE id=?",
                    (APPLIED, json.dumps(undo), self.now(), self._brief(before), self._brief(after),
                     "approved by you" if approved else "auto-applied (prompt lesson)", cid))
        self._audit("applied", id=cid, kind=r["kind"], approved=approved)
        return (f"#{cid} {r['summary']}: applied. Offline benchmark {before['summary']['passed']} -> {after['summary']['passed']}"
                f"/{after['summary']['total']} (no case got worse).")

    def _do(self, kind: str, payload: dict) -> dict:
        if kind == "lesson":
            mid = self.app.memory.add(payload["text"], "lesson", "learned-correction", 3, source="learned from your correction")
            return {"memory_id": mid}
        if kind == "shortcut":
            from .phrases import norm
            ph = self.app.phrases
            key = norm(payload["text"])
            if ph.db.one("SELECT 1 AS x FROM shortcuts WHERE key=?", (key,)):
                raise ValueError("there is already a shortcut for that phrase")
            if payload["tool"] not in self.app.registry.names():
                raise ValueError(f"the tool {payload['tool']} isn't available")
            ph.db.run("INSERT INTO shortcuts(key,text,tool,args,created) VALUES(?,?,?,?,?)",
                      (key, payload["text"], payload["tool"], json.dumps(payload.get("args") or {}, sort_keys=True, default=str), self.now()))
            return {"shortcut_key": key}
        raise ValueError(f"unknown change kind {kind}")

    def _undo(self, kind: str, undo: dict) -> None:
        if kind == "lesson" and undo.get("memory_id"):
            self.app.memory.forget(int(undo["memory_id"]))
        elif kind == "shortcut" and undo.get("shortcut_key"):
            self.app.phrases.db.run("DELETE FROM shortcuts WHERE key=?", (undo["shortcut_key"],))

    def rollback(self, cid: int, why: str = "rolled back by you") -> str:
        r = self.db.one("SELECT * FROM learn_changes WHERE id=?", (int(cid),))
        if not r:
            raise KeyError(f"no learned change #{cid}")
        if r["status"] != APPLIED:
            return f"#{cid} isn't applied (status: {r['status']})."
        self._undo(r["kind"], json.loads(r["undo"] or "{}"))
        self.db.run("UPDATE learn_changes SET status='rolled_back', note=? WHERE id=?", (why[:200], cid))
        self._audit("rolled_back", id=cid, why=why[:120])
        return f"#{cid} {r['summary']}: rolled back."

    def reject(self, cid: int) -> str:
        n = self.db.run("UPDATE learn_changes SET status='rejected' WHERE id=? AND status=?", (int(cid), PROPOSED))
        return f"#{cid} discarded." if n else f"#{cid} isn't waiting for a decision."

    # ------------------------------------------------------------------ 3. the cycle + the benchmark hook
    def cycle(self) -> list[str]:
        """Called from intel/evolve.py: file proposals from recent corrections, auto-apply prompt lessons (gated)."""
        out = [f"proposed #{p['id']} {p['summary']}" for p in self.propose()]
        if self.cfg.get("learning.auto_apply_lessons", True):
            for r in self.db.query("SELECT id FROM learn_changes WHERE status=? AND kind='lesson' ORDER BY id LIMIT 5", (PROPOSED,)):
                try:
                    out.append(self.apply(r["id"]))
                except Exception as e:  # noqa: BLE001
                    out.append(f"#{r['id']}: {e}")
        return out

    def after_benchmark(self, res: dict) -> list[str]:
        """Called after every stored task-benchmark run. If it regressed against the previous run of the same mode/model, roll back the
        learned changes applied since then that can affect that mode (offline: shortcuts; model: shortcuts and lessons)."""
        d = res.get("diff")
        if not d or not d.get("regressions"):
            return []
        prev = self.db.one("SELECT ts FROM taskbench_runs WHERE id=?", (d["old"],))
        since = prev["ts"] if prev else 0
        kinds = ("shortcut",) if res.get("mode") == "offline" else ("shortcut", "lesson")
        out = []
        for r in self.db.query("SELECT id, kind FROM learn_changes WHERE status=? AND applied_ts>=? ORDER BY id DESC", (APPLIED, since)):
            if r["kind"] in kinds:
                out.append(self.rollback(r["id"], "benchmark regressed: " + ", ".join(d["regressions"][:3])))
        return out

    # ------------------------------------------------------------------ reporting
    def history(self, n: int = 30) -> list[dict]:
        return self.db.query("SELECT id, ts, kind, summary, status, evidence, applied_ts, bench_before, bench_after, note FROM learn_changes "
                             "ORDER BY id DESC LIMIT ?", (int(n),))

    def text(self, n: int = 15) -> str:
        rows = self.history(n)
        if not rows:
            return "No learned changes yet. They come from your corrections ('no, the other one', thumbs-down, then what worked)."
        lines = ["Learned changes (newest first):"]
        for r in rows:
            when = time.strftime("%b %d %H:%M", time.localtime(r["ts"]))
            lines.append(f"  #{r['id']} {when} [{r['status']}] {r['summary']} (seen {r['evidence']}x)" + (f" - {r['note']}" if r["note"] else ""))
        waiting = [r for r in rows if r["status"] == PROPOSED and r["kind"] == "shortcut"]
        if waiting:
            lines.append("Waiting for your OK: " + ", ".join(f"#{r['id']}" for r in waiting) + " (say 'approve learned change N').")
        return "\n".join(lines)
