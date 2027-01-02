"""Skill learning: Pakman gets better at *your* recurring jobs.

After a task succeeds with several tool calls, the working sequence is saved as a 'recipe'. When a similar request comes
in later, the best matching recipes are shown to the model as proven examples, so it plans faster and makes fewer mistakes.
Recipes that keep working rise in rank; ones that are followed by failures fade.

Safety design:
 * a recipe is only a HINT in the prompt - every action it suggests still goes through the Guardian like any other;
 * runs that touched untrusted content (web pages, clipboard, downloads) are never learned from, so a malicious page
   cannot plant a recipe;
 * a run where any step reported success but failed its own check (verified False) is never learned from;
 * secrets are redacted and large payloads are dropped before saving; you can list and delete recipes any time.
"""
from __future__ import annotations

import json
import re
import time

from ..util import redact, short

_STOP = set("a an the to of and or for in on at my me i you please can could would pls it is this that with from into then".split())
_SKIP_TOOLS = ("system.time", "memory.", "skill.", "tools.find", "status.", "learning.", "briefing.")
_BULKY = ("content", "code", "text")


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_.+-]{2,}", text.lower()) if w not in _STOP}


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def clean_args(args: dict) -> dict:
    out = {}
    for k, v in (args or {}).items():
        if k in _BULKY and isinstance(v, str) and len(v) > 80:
            out[k] = "<text omitted>"
        elif isinstance(v, str):
            out[k] = short(redact(v), 160)
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        else:
            out[k] = short(redact(json.dumps(v, default=str)), 160)
    return out


class Skills:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg
        db.script("""
        CREATE TABLE IF NOT EXISTS skills(id INTEGER PRIMARY KEY, created REAL, last_used REAL, request TEXT, steps TEXT,
                                          uses INTEGER DEFAULT 0, wins INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1);
        """)

    # ---------------------------------------------------------------- learning
    def learn(self, prompt: str, steps: list[dict], ok: bool, source: str = "user") -> int | None:
        """Save a recipe from a finished run, if it qualifies. Returns the skill id or None."""
        if not self.cfg.get("learning.auto_skills", True) or not ok or source not in ("user", "voice", "chat", "api"):
            return None
        if any(s.get("untrusted") for s in steps):
            return None                                   # never learn from runs that read outside content
        if any(s.get("ok") and s.get("verified") is False for s in steps):
            return None                                   # a step said 'done' but its check failed: not a way that worked
        good = [s for s in steps if s.get("ok") and not s["tool"].startswith(_SKIP_TOOLS)]
        if len(good) < 2 or len(prompt) < 8 or len(prompt) > 400:
            return None
        recipe = [{"tool": s["tool"], "args": clean_args(s.get("args") or {})} for s in good][:12]
        # a recipe that retries the same call twice in a row is noise
        recipe = [r for i, r in enumerate(recipe) if i == 0 or r != recipe[i - 1]]
        similar = self._most_similar(prompt)
        if similar and similar[1] >= 0.6:
            row = similar[0]
            old = json.loads(row["steps"])
            keep = recipe if len(recipe) <= len(old) else old          # prefer the shorter way that also worked
            self.db.run("UPDATE skills SET steps=?, wins=wins+1, uses=uses+1, last_used=?, enabled=1 WHERE id=?",
                        (json.dumps(keep), time.time(), row["id"]))
            return row["id"]
        sid = self.db.run("INSERT INTO skills(created,last_used,request,steps,uses,wins) VALUES(?,?,?,?,1,1)",
                          (time.time(), time.time(), short(redact(prompt), 300), json.dumps(recipe)))
        self._prune()
        return sid

    def _most_similar(self, prompt: str):
        best = None
        for row in self.db.query("SELECT * FROM skills WHERE enabled=1"):
            s = similarity(prompt, row["request"])
            if best is None or s > best[1]:
                best = (row, s)
        return best

    def _prune(self, keep: int = 300) -> None:
        self.db.run("DELETE FROM skills WHERE id IN (SELECT id FROM skills ORDER BY (wins*1.0/(uses+1)) DESC, last_used DESC LIMIT -1 OFFSET ?)", (keep,))

    # ---------------------------------------------------------------- using
    def relevant(self, query: str, k: int = 2, threshold: float = 0.3) -> list[dict]:
        scored = []
        for row in self.db.query("SELECT * FROM skills WHERE enabled=1"):
            sim = similarity(query, row["request"])
            if sim >= threshold:
                reliability = (row["wins"] + 1) / (row["uses"] + 2)
                scored.append((sim * (0.5 + reliability), row))
        scored.sort(key=lambda x: -x[0])
        return [r for _, r in scored[:k]]

    def render(self, row: dict) -> str:
        steps = json.loads(row["steps"])
        lines = [f"- For a request like \"{short(row['request'], 90)}\" this worked ({row['wins']}x):"]
        for i, s in enumerate(steps, 1):
            lines.append(f"    {i}. {s['tool']} {json.dumps(s['args'], default=str)}")
        return "\n".join(lines)

    def record_outcome(self, ids: list[int], success: bool) -> None:
        for sid in ids:
            self.db.run("UPDATE skills SET uses=uses+1, wins=wins+?, last_used=? WHERE id=?", (1 if success else 0, time.time(), sid))
            row = self.db.one("SELECT uses, wins FROM skills WHERE id=?", (sid,))
            if row and row["uses"] >= 5 and row["wins"] / row["uses"] < 0.3:
                self.db.run("UPDATE skills SET enabled=0 WHERE id=?", (sid,))      # keeps failing: retire it

    # ---------------------------------------------------------------- management
    def list(self, n: int = 30) -> list[dict]:
        return self.db.query("SELECT * FROM skills ORDER BY wins DESC, last_used DESC LIMIT ?", (n,))

    def forget(self, sid: int) -> bool:
        return self.db.run("DELETE FROM skills WHERE id=?", (sid,)) > 0

    def count(self) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM skills")["n"]

    def describe(self, n: int = 20) -> str:
        rows = self.list(n)
        if not rows:
            return "No learned skills yet - they appear after Pakman completes multi-step tasks for you."
        return "\n".join(f"#{r['id']} [{r['wins']}/{r['uses']} {'on' if r['enabled'] else 'retired'}] {short(r['request'], 70)} -> "
                         + " > ".join(s['tool'] for s in json.loads(r['steps'])) for r in rows)
