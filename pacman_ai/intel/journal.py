"""A private journal with reflection prompts (blueprint 613), controlled by the user.

* Entries are the user's own words. `add` stores only text the user actually said or typed in the newest turn (the tool checks),
  so a model or a web page can't write in the journal.
* Reading happens only when the user asks for their journal in their own words. Entries never go into memory or learning.
* Deleting one entry asks first. Prompts are fixed questions; no model writes them.
"""
from __future__ import annotations

import time

PROMPTS = (
    "What went well today, and why?",
    "What's one thing that's been on your mind this week?",
    "What would make tomorrow a good day?",
    "Who helped you recently, and how?",
    "What did you learn today - about anything?",
    "What are you putting off, and what's the smallest first step?",
    "What made you laugh or smile recently?",
    "What's something you're proud of this month?",
    "If today had a title, what would it be?",
    "What do you want to remember about this week?",
)


class Journal:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY, ts REAL, text TEXT);")

    def add(self, text: str) -> str:
        t = str(text or "").strip()
        if not t:
            raise ValueError("say what to write, e.g. 'journal: today was a good day'")
        n = self.db.run("INSERT INTO journal(ts, text) VALUES (?, ?)", (time.time(), t[:5000]))
        return f"Saved to your journal (entry #{n}). Only you can read it back: say 'read my journal'."

    def read(self, days: int = 7, query: str = "", limit: int = 20) -> str:
        since = time.time() - max(1, int(days)) * 86400
        sql, params = "SELECT * FROM journal WHERE ts >= ?", [since]
        if query.strip():
            sql += " AND LOWER(text) LIKE ?"
            params.append(f"%{query.strip().lower()}%")
        rows = self.db.query(sql + " ORDER BY ts DESC LIMIT ?", (*params, int(limit)))
        if not rows:
            return "No journal entries" + (f" about '{query}'" if query.strip() else "") + f" in the last {int(days)} day(s)."
        return "\n".join(f"#{r['id']}  {time.strftime('%a %d %b %H:%M', time.localtime(r['ts']))}  {r['text']}" for r in rows)

    def delete(self, entry_id) -> str:
        n = self.db.run("DELETE FROM journal WHERE id=?", (int(entry_id),))
        return f"Deleted journal entry #{int(entry_id)}." if n else f"There's no journal entry #{entry_id}."

    @staticmethod
    def prompt(now: float | None = None) -> str:
        day = time.localtime(now if now is not None else time.time()).tm_yday
        return "Today's reflection question: " + PROMPTS[day % len(PROMPTS)] + " (Say 'journal: ...' to write your answer.)"
