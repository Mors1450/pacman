"""Curiosity: PacMan teaches itself from the web while you're away.
It keeps a learning AGENDA (topics it wants to know), researches a few per cycle (several sources, reliability-scored, cited), and stores
a short sourced note in its knowledge base, so next time you ask something related it already knows. Topics come from: what you tell it
to learn, your own `learning.interests` list, and its own recurring mistakes ("how do I fix X errors with tool Y").
Safety rules (deliberate):
  * Learned text is web content = UNTRUSTED DATA. It is only ever shown to the model as reference material inside <untrusted_content>.
    It never becomes a tool, a skill, a protocol, a preference, or a line of PacMan's own code. Self-edits still need your approval.
  * Privacy: search queries leave your PC, so topics that look personal (emails, long numbers, secrets, your goals unless you opt in) are skipped.
  * Limits: a few topics per day (learning.web.max_topics_per_day), single-source notes are labelled low-confidence, notes expire and are
    re-researched after 45 days, and everything can be listed and forgotten."""
from __future__ import annotations

import json
import re
import time

from ..util import redact

SOURCE_PREFIX = "web-learned://"
PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.\w+|\d{6,}|password|passwd|secret|token|api[ _-]?key|ssn|credit card", re.I)


def slug(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:60]


def clean_topic(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.+#/'-]", " ", t or "")).strip()[:120]


class Curiosity:
    def __init__(self, db, kb, research, cfg, mistakes, goals=None, bus=None):
        self.db, self.kb, self.research, self.cfg, self.mistakes, self.goals, self.bus = db, kb, research, cfg, mistakes, goals, bus
        db.script("""
CREATE TABLE IF NOT EXISTS agenda(id INTEGER PRIMARY KEY, topic TEXT UNIQUE, why TEXT, priority INTEGER DEFAULT 3, status TEXT DEFAULT 'pending',
    added REAL, last_run REAL, runs INTEGER DEFAULT 0, confidence TEXT, note TEXT);""")

    # ---------------------------------------------------------------- agenda
    def add(self, topic: str, why: str = "you asked", priority: int = 3) -> str:
        t = clean_topic(topic)
        if len(t) < 3:
            raise ValueError("what should I learn about?")
        if PERSONAL.search(topic or ""):                      # check the RAW text: cleaning strips '@' and would hide emails
            raise ValueError("that looks personal; web searches leave your PC, so I won't research it. Rephrase it generically.")
        row = self.db.one("SELECT * FROM agenda WHERE topic=? COLLATE NOCASE", (t,))
        if row:
            self.db.run("UPDATE agenda SET status='pending', priority=MIN(priority, ?) WHERE id=?", (priority, row["id"]))
            return f"'{t}' is already on my list; moved it up."
        self.db.run("INSERT INTO agenda(topic,why,priority,added) VALUES(?,?,?,?)", (t, why[:80], priority, time.time()))
        return f"Added '{t}' to what I'm learning. I'll research it in the next cycle (or say 'learn now')."

    def refill(self) -> int:
        """Let PacMan decide what it should study next (privacy-filtered)."""
        n = 0
        # Pakman's own mistakes are NOT researched on the web any more: "linux how to fix not_found errors in app commands" taught
        # nothing on a Windows PC and showed up as nonsense in the briefing. Mistakes become lessons in intel/mistakes.py instead.
        self.db.run("DELETE FROM agenda WHERE status='pending' AND topic LIKE 'linux how to fix %'")
        for i in self.cfg.get("learning.interests", []) or []:
            try:
                if not self.db.one("SELECT 1 x FROM agenda WHERE topic=? COLLATE NOCASE", (clean_topic(i),)):
                    self.add(i, "one of your interests", 4)
                    n += 1
            except ValueError:
                pass
        if self.cfg.get("learning.web.use_goals", False) and self.goals:
            for g in self.goals.list("active")[:3]:
                try:
                    if not self.db.one("SELECT 1 x FROM agenda WHERE topic LIKE ?", (f"how to {clean_topic(g['title'])[:50]}%",)):
                        self.add(f"how to {g['title']}", "it helps one of your goals", 3)
                        n += 1
                except ValueError:
                    pass
        # refresh stale knowledge
        stale = time.time() - 45 * 86400
        n += self.db.changed("UPDATE agenda SET status='pending' WHERE status='done' AND last_run<?", (stale,))
        return n

    def agenda(self) -> str:
        rows = self.db.query("SELECT * FROM agenda ORDER BY status='done', priority, added")
        return "\n".join(f"[{r['id']}] {r['status']:8} {r['topic']}  ({r['why']}" + (f", confidence: {r['confidence']}" if r["confidence"] else "") + ")" for r in rows) \
            or "Nothing on my learning list. Tell me: 'learn about <topic>'."

    # ---------------------------------------------------------------- learning
    def _today_count(self) -> int:
        start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
        return self.db.one("SELECT COUNT(*) n FROM agenda WHERE last_run>=?", (start,))["n"]

    def learn_one(self, row: dict) -> str:
        topic = row["topic"]
        sources = self.research.gather(topic, "normal")
        if len(sources) < 1:
            self.db.run("UPDATE agenda SET last_run=?, runs=runs+1, status=CASE WHEN runs>=2 THEN 'failed' ELSE 'pending' END WHERE id=?", (time.time(), row["id"]))
            return f"{topic}: couldn't reach any usable sources"
        body, how = self.research.synthesize(topic, sources)
        from . import verify
        sup = verify.citation_support(body, sources)
        hosts = {s["host"] for s in sources}
        conf = "high" if len(hosts) >= 3 and sup["multi_source"] >= sup["single_source"] else "medium" if len(hosts) >= 2 else "low (single source)"
        body = redact(re.sub(r"[\x00-\x08\x0b-\x1f]", "", body))[:4000]
        urls = "; ".join(s["url"] for s in sources)
        note = (f"LEARNED {time.strftime('%Y-%m-%d')} about \"{topic}\" (confidence {conf}; written by {how}; web content, verify before relying on it)\n"
                f"{body}\nSources: {urls}")
        src = SOURCE_PREFIX + slug(topic)
        self.db.run("DELETE FROM kb_chunks WHERE source=?", (src,))
        from ..core.knowledge import chunk_text
        for i, c in enumerate(chunk_text(note)):
            self.db.run("INSERT INTO kb_chunks(source,idx,text,ts) VALUES (?,?,?,?)", (src, i, c, time.time()))
        self.db.run("UPDATE agenda SET status='done', last_run=?, runs=runs+1, confidence=?, note=? WHERE id=?",
                    (time.time(), conf, f"{len(sources)} sources", row["id"]))
        return f"{topic}: learned from {len(sources)} sources (confidence {conf})"

    def cycle(self, force_n: int = 0) -> list[str]:
        """One learning pass. Respects the daily cap unless the user explicitly asked (force_n)."""
        cap = int(self.cfg.get("learning.web.max_topics_per_day", 6))
        if not force_n:
            if not self.cfg.get("learning.web.enabled", True):
                return []
            self.refill()
        # never study its own error messages on the web ("linux how to fix ... errors in ... commands"): it taught nothing and showed up as jargon
        self.db.run("DELETE FROM agenda WHERE topic LIKE '%how to fix % errors in %' OR topic LIKE 'how to avoid % errors when using %'")
        room = force_n or max(0, min(2, cap - self._today_count()))
        out = []
        for row in self.db.query("SELECT * FROM agenda WHERE status='pending' ORDER BY priority, added LIMIT ?", (room,)):
            try:
                out.append(self.learn_one(row))
            except Exception as e:  # noqa: BLE001
                out.append(f"{row['topic']}: failed ({str(e)[:80]})")
        if out and self.bus:
            self.bus.publish("learned", text="; ".join(out)[:300])
        return out

    def report(self, days: int = 7) -> str:
        rows = self.db.query("SELECT * FROM agenda WHERE status='done' AND last_run>? ORDER BY last_run DESC", (time.time() - days * 86400,))
        return "\n".join(f"{time.strftime('%b %d', time.localtime(r['last_run']))}  {r['topic']}  [{r['confidence']}]" for r in rows) or "Nothing new learned recently."

    def recent_count(self, hours: float = 20) -> list[str]:
        return [r["topic"] for r in self.db.query("SELECT topic FROM agenda WHERE status='done' AND last_run>?", (time.time() - hours * 3600,))]

    def forget(self, key: str) -> str:
        rows = self.db.query("SELECT * FROM agenda WHERE id=? OR topic LIKE ?", (int(key) if str(key).isdigit() else -1, f"%{key}%"))
        for r in rows:
            self.db.run("DELETE FROM kb_chunks WHERE source=?", (SOURCE_PREFIX + slug(r["topic"]),))
            self.db.run("DELETE FROM agenda WHERE id=?", (r["id"],))
        return f"forgot {len(rows)} topic(s)" if rows else "nothing matched"
