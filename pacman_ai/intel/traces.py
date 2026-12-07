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
        # Existing installs are upgraded in place; no trace history is discarded.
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
        return self.db.run("DELETE FROM traces")
