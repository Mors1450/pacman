"""Learning: preferences you tell Pakman, lessons from mistakes, and your thumbs-up/down feedback are stored
in memory and recalled into future prompts. Optional 'reflection' asks the model to distil lessons after a task."""
from __future__ import annotations

import json
import re

from ..core.memory import Memory


class Learning:
    def __init__(self, memory: Memory, mistakes, cfg, router=None):
        self.memory, self.mistakes, self.cfg, self.router = memory, mistakes, cfg, router

    def preference(self, text: str) -> int:
        return self.memory.add(text, kind="preference", importance=3, source="your stated preference")

    def lesson(self, text: str, tags: str = "") -> int:
        return self.memory.add(text, kind="lesson", tags=tags, importance=2, source="your feedback" if tags == "feedback" else "a lesson Pakman learned")

    on_rate = None                                   # set by the app: callback(rating) to tag the latest training trace

    def feedback(self, rating: int, note: str = "", prompt: str = "", answer: str = "") -> str:
        if self.on_rate:
            self.on_rate(rating)
        if rating < 0:
            self.mistakes.record("user_feedback", {"prompt": prompt[:120]}, note or "user marked the answer as bad", "user")
            if note:
                self.lesson(f"User was unhappy when asked '{prompt[:80]}': {note}", "feedback")
            return "Noted - I'll avoid that next time."
        if note:
            self.memory.add(f"User liked this approach: {note}", kind="lesson", tags="feedback", importance=2, source="your feedback")
        return "Glad that worked."

    def relevant(self, query: str, k: int = 3) -> list[str]:
        prefs = self.memory.search(query, k, kind="preference")
        lessons = self.memory.search(query, k, kind="lesson")
        return [m["text"] for m in prefs + lessons][: k * 2]

    def always_on_preferences(self, k: int = 5) -> list[str]:
        return [m["text"] for m in self.memory.recent(k, kind="preference")]

    def reflect(self, prompt: str, answer: str, steps: list[dict]) -> list[str]:
        """Ask the (fast) model for 0-2 durable lessons. Off by default; costs one extra model call."""
        if not self.cfg.get("learning.auto_reflect") or not self.router or self.router.active_label() == "offline":
            return []
        trace = "; ".join(f"{s['tool']}={'ok' if s['ok'] else 'FAILED'}" for s in steps)[:600]
        sys = "You extract durable, reusable lessons from an assistant's task. Reply with JSON only: {\"lessons\": [\"...\"]}"
        msg = f"Task: {prompt[:300]}\nTools: {trace}\nOutcome: {answer[:300]}\nGive at most 2 short lessons (or an empty list)."
        try:
            comp = self.router.complete([{"role": "user", "content": msg}], sys, hint="simple", max_tokens=300, json_mode=True)
            m = re.search(r"\{.*\}", comp.text, re.S)
            lessons = json.loads(m.group(0)).get("lessons", []) if m else []
        except Exception:
            return []
        saved = []
        for text in lessons[:2]:
            if isinstance(text, str) and 10 < len(text) < 300:
                self.lesson(text, "reflection")
                saved.append(text)
        return saved

    def consolidate(self, traces) -> list[str]:
        """Nightly: read the last day's CLEAN exchanges and keep durable facts about the owner (preferences, projects, routines)."""
        if not self.router or self.router.active_label() == "offline":
            return []
        rows = traces.recent()
        if len(rows) < 3:
            return []
        digest = "\n".join(f"- user: {r['prompt'][:160]} | Pakman: {r['answer'][:120]}" for r in rows)
        sys = ("You maintain a long-term memory about an assistant's owner. From these recent exchanges, extract at most 5 DURABLE facts about the "
               "owner (name, preferences, projects, routines, tools they use). Skip one-off requests. Reply JSON only: {\"facts\": [\"...\"]}")
        try:
            comp = self.router.complete([{"role": "user", "content": digest}], sys, hint="simple", max_tokens=400, json_mode=True)
            m = re.search(r"\{.*\}", comp.text, re.S)
            facts = json.loads(m.group(0)).get("facts", []) if m else []
        except Exception:
            return []
        saved = []
        for f in facts[:5]:
            if isinstance(f, str) and 10 < len(f) < 220:
                self.memory.add(f, "fact", "auto-learned", 2, source="learned from a conversation")
                saved.append(f)
        return saved

    def stats(self) -> dict:
        db = self.memory.db
        rows = db.query("SELECT kind, COUNT(*) AS n FROM memories GROUP BY kind")
        return {r["kind"]: r["n"] for r in rows}
