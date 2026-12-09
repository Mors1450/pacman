"""Training traces: Pakman records its own clean, successful work (the exact conversation: prompt -> tool call -> result -> ... ->
answer) in a local table. Export them as a JSONL dataset and you can fine-tune a model on YOUR usage - that is how the model itself
becomes yours rather than a generic download. Nothing leaves your machine; secrets are redacted; runs that touched web/clipboard/
download content, failed, or used failing tools are never recorded; /bad ratings exclude a run."""
from __future__ import annotations

import json
import time

from ..util import redact


class Traces:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg
        db.script("""
        CREATE TABLE IF NOT EXISTS traces(id INTEGER PRIMARY KEY, ts REAL, source TEXT, prompt TEXT, system TEXT, convo TEXT,
                                          steps INTEGER, rating INTEGER DEFAULT 0, agent TEXT DEFAULT 'generalist',
                                          provider TEXT DEFAULT '', elapsed REAL DEFAULT 0);
        """)
        db.script("""
        CREATE TABLE IF NOT EXISTS trace_runs(
            id INTEGER PRIMARY KEY, ts REAL NOT NULL, task_id TEXT, source TEXT, prompt TEXT, answer TEXT,
            status TEXT, provider TEXT, model TEXT DEFAULT '', agent TEXT, complexity TEXT, domain TEXT, elapsed REAL,
            model_calls INTEGER DEFAULT 0, step_count INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS trace_steps(
            id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, step_index INTEGER, tool TEXT, ok INTEGER,
            elapsed REAL, args TEXT, result TEXT, untrusted INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_trace_runs_ts ON trace_runs(ts);
        CREATE INDEX IF NOT EXISTS idx_trace_steps_run ON trace_steps(run_id);
        """)
        # Existing installs are upgraded in place; no trace history is discarded.
        run_columns = {r["name"] for r in db.query("PRAGMA table_info(trace_runs)")}
        if "model" not in run_columns:
            db.script("ALTER TABLE trace_runs ADD COLUMN model TEXT DEFAULT ''")
        columns = {r["name"] for r in db.query("PRAGMA table_info(traces)")}
        for name, declaration in (("agent", "TEXT DEFAULT 'generalist'"), ("provider", "TEXT DEFAULT ''"), ("elapsed", "REAL DEFAULT 0")):
            if name not in columns:
                db.script(f"ALTER TABLE traces ADD COLUMN {name} {declaration}")

    def record(self, source: str, prompt: str, system: str, convo: list[dict], steps: list[dict], ok: bool,
               agent: str = "generalist", provider: str = "", elapsed: float = 0.0) -> int | None:
        if not self.cfg.get("learning.record_traces", True) or not ok or source not in ("user", "voice", "chat", "api"):
            return None
        if any(s.get("untrusted") or not s.get("ok") for s in steps) or len(steps) > 8 or len(prompt) < 4:
            return None
        clean = [{"role": m["role"], "content": redact(m["content"])[:1500]} for m in convo]
        tid = self.db.run("INSERT INTO traces(ts,source,prompt,system,convo,steps,agent,provider,elapsed) VALUES(?,?,?,?,?,?,?,?,?)",
                          (time.time(), source, redact(prompt)[:400], redact(system), json.dumps(clean), len(steps),
                           str(agent)[:40], str(provider)[:40], max(0.0, float(elapsed))))
        self.db.run("DELETE FROM traces WHERE id NOT IN (SELECT id FROM traces ORDER BY id DESC LIMIT 5000)")
        return tid

    def record_run(self, task_id: str, source: str, prompt: str, answer: str, ok: bool, provider: str,
                   model: str = "", agent: str = "generalist", complexity: str = "", domain: str = "",
                   elapsed: float = 0.0, model_calls: int = 0, steps: list[dict] | None = None) -> int | None:
        """Store a redacted execution trace, including failures, for local diagnostics and benchmarks.

        Untrusted tool output is deliberately omitted. Recording follows the existing local
        learning opt-in and never sends telemetry off-device.
        """
        # Detailed task capture is a separate, explicit opt-in because it stores prompts and answers.
        if not self.cfg.get("learning.record_execution_details", False):
            return None
        source = str(source)[:32]
        if source not in ("user", "voice", "chat", "api", "phone", "desktop"):
            return None
        clean_prompt = redact(str(prompt))[:800]
        clean_answer = redact(str(answer))[:1200]
        run_id = self.db.run(
            "INSERT INTO trace_runs(ts,task_id,source,prompt,answer,status,provider,model,agent,complexity,domain,elapsed,model_calls,step_count) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), str(task_id)[:80], source, clean_prompt, clean_answer,
             "done" if ok else "failed", str(provider)[:80], str(model)[:120], str(agent)[:40],
             str(complexity)[:32], str(domain)[:48], max(0.0, float(elapsed)),
             max(0, int(model_calls)), len(steps or [])))
        for index, step in enumerate((steps or [])[:32]):
            untrusted = bool(step.get("untrusted"))
            args = step.get("args") if isinstance(step.get("args"), dict) else {}
            # Keep argument shape for diagnostics, never persist raw values such as paths, queries or message text.
            arg_shape = {str(key)[:80]: type(value).__name__ for key, value in args.items()}
            safe_args = json.dumps(arg_shape, ensure_ascii=False)[:1200]
            result = "" if untrusted else redact(str(step.get("summary", "")))[:1200]
            self.db.run(
                "INSERT INTO trace_steps(run_id,step_index,tool,ok,elapsed,args,result,untrusted) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, index, str(step.get("tool", ""))[:100], int(bool(step.get("ok"))),
                 max(0.0, float(step.get("elapsed", 0.0) or 0.0)), safe_args, result, int(untrusted)))
        self.db.run("DELETE FROM trace_runs WHERE id NOT IN (SELECT id FROM trace_runs ORDER BY id DESC LIMIT 5000)")
        self.db.run("DELETE FROM trace_steps WHERE run_id NOT IN (SELECT id FROM trace_runs)")
        return run_id

    def run_report(self, limit: int = 100) -> dict:
        rows = self.db.query(
            "SELECT status, provider, model, COUNT(*) AS n, AVG(elapsed) AS avg_secs "
            "FROM trace_runs GROUP BY status, provider, model ORDER BY n DESC")
        recent = self.db.query(
            "SELECT id,ts,task_id,status,provider,model,agent,complexity,domain,elapsed,model_calls,step_count "
            "FROM trace_runs ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 500)),))
        totals = self.db.one(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS ok, "
            "AVG(elapsed) AS avg_secs FROM trace_runs")
        return {"total": int(totals["n"] or 0), "completed": int(totals["ok"] or 0),
                "failed": int((totals["n"] or 0) - (totals["ok"] or 0)),
                "avg_secs": float(totals["avg_secs"] or 0), "by_provider": rows, "recent": recent}

    def rate_last(self, rating: int) -> None:
        self.db.run("UPDATE traces SET rating=? WHERE id=(SELECT MAX(id) FROM traces)", (int(rating),))

    def count(self, usable_only: bool = True) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM traces" + (" WHERE rating>=0" if usable_only else ""))["n"]

    def with_tools(self) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM traces WHERE rating>=0 AND steps>0")["n"]

    def export(self, path: str, min_steps: int = 0) -> dict:
        rows = self.db.query("SELECT * FROM traces WHERE rating>=0 AND steps>=? ORDER BY id", (min_steps,))
        seen, n = set(), 0
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                key = (r["prompt"].lower().strip(), r["steps"])
                if key in seen:
                    continue
                seen.add(key)
                msgs = [{"role": "system", "content": r["system"]}] + json.loads(r["convo"])
                f.write(json.dumps({"messages": msgs}, ensure_ascii=False) + "\n")
                n += 1
        return {"examples": n, "with_tool_use": sum(1 for r in rows if r["steps"] > 0), "path": path}

    def recent(self, hours: float = 26, limit: int = 40) -> list[dict]:
        rows = self.db.query("SELECT prompt, convo FROM traces WHERE rating>=0 AND ts>? ORDER BY id DESC LIMIT ?", (time.time() - hours * 3600, limit))
        out = []
        for r in rows:
            try:
                final = json.loads(json.loads(r["convo"])[-1]["content"]).get("final", "")
            except (ValueError, KeyError, IndexError, TypeError):
                final = ""
            out.append({"prompt": r["prompt"], "answer": str(final)[:300]})
        return out

    def clear(self) -> int:
        """Clear both training examples and detailed execution telemetry."""
        count = self.db.run("DELETE FROM traces")
        self.db.run("DELETE FROM trace_steps")
        self.db.run("DELETE FROM trace_runs")
        return count
