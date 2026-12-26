"""How you talk: clean up what the microphone heard, and learn the things you say over and over so they become instant.

1. `clean()`    - removes "um", "uh", "hey pacman", "could you maybe please", "...for me", "...thanks" so the command parser and the model see
                  the request itself. Conservative: "can you hear me" is left alone; it only strips polite wrappers in front of real command words.
2. `Phrases`    - remembers (locally, redacted) what you asked and how it went. When you've said the same thing 3+ times, it needed the model
                  every time, and it always did the same single successful action, that's a SHORTCUT CANDIDATE. Say "learn that" (or
                  `phrases.learn`) and the exact phrase becomes an instant command - no model, same safety checks (the Guardian still asks
                  about anything risky). It never creates a shortcut on its own, and you can list or delete them (`phrases.forget`)."""
from __future__ import annotations

import json
import re
import time

from ..util import redact

FILLERS = re.compile(r"\b(?:u+m+|u+h+|e+r+m*|a+h+|h+m+|you know|i mean)\b[,.]?\s*", re.I)
LEAD_WORDS = re.compile(r"^(?:(?:hey|hi|ok|okay|alright|all right|so|well|and|now|yo|then|right)[, ]+)+", re.I)
WAKE = re.compile(r"^(?:pa[ck][\s-]?man)[, ]+", re.I)
COMMAND_WORDS = ("open|play|pause|stop|resume|skip|turn|set|put|show|tell|text|email|call|remind|search|find|look|read|write|make|create|start|"
                 "launch|close|mute|unmute|lock|take|send|add|remove|delete|check|run|switch|go|lower|raise|turn|what|what's|whats|how|who|when|where|"
                 "give|bring|pull|list|save|back|log|mark|move|help|explain|translate|calculate|convert|do|get|schedule|cancel|set")
POLITE = re.compile(r"^(?:(?:could|can|would|will) you|i (?:want|need|would like|'d like|wanna) you to|i want to|i need to|i'd like to|please)\s+"
                    r"(?:(?:please|maybe|just|kindly|quickly)\s+)*(?=(?:" + COMMAND_WORDS + r")\b)", re.I)
TRAIL = re.compile(r"[, ]+(?:please|thanks|thank you|for me|right now|real quick|quickly)$", re.I)


def clean(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return t
    orig = t
    t = FILLERS.sub("", t)
    for _ in range(3):
        before = t
        t = WAKE.sub("", LEAD_WORDS.sub("", t.strip()))
        t = re.sub(r"^(?:please)[, ]+", "", t, flags=re.I)
        t = POLITE.sub("", t)
        if t == before:
            break
    t = TRAIL.sub("", t.strip())
    t = re.sub(r"\s{2,}", " ", t).strip(" ,")
    if not t or t.lower() in ("pacman", "hey", "okay", "ok"):
        return orig                                       # nothing but filler/wake word: keep what was said
    return t


def norm(text: str) -> str:
    """Key used to recognise 'the same thing again'."""
    return re.sub(r"[^a-z0-9' ]+", "", clean(text).lower()).strip()


class Phrases:
    MIN_REPEATS = 3
    MAX_SHORTCUTS = 200

    def __init__(self, db, cfg=None, now=time.time):
        self.db, self.cfg, self.now = db, cfg, now
        self.last: dict | None = None            # the most recent successful single-action request (for "learn that")
        db.script("""CREATE TABLE IF NOT EXISTS phrase_log(id INTEGER PRIMARY KEY, ts REAL, key TEXT, text TEXT, tool TEXT, args TEXT, ok INTEGER, path TEXT, secs REAL);
                     CREATE INDEX IF NOT EXISTS phrase_key ON phrase_log(key, ts);
                     CREATE TABLE IF NOT EXISTS shortcuts(id INTEGER PRIMARY KEY, key TEXT UNIQUE, text TEXT, tool TEXT, args TEXT, uses INTEGER DEFAULT 0, created REAL);""")

    def _on(self) -> bool:
        try:
            return bool(self.cfg.get("learning.phrases", True)) if self.cfg else True
        except Exception:  # noqa: BLE001
            return True

    # ---- recording
    def record(self, text: str, steps: list[dict], ok: bool, path: str, secs: float, source: str = "user") -> None:
        if not self._on() or source not in ("user", "voice") or not text or len(text) > 200:
            return
        key = norm(text)
        if not key:
            return
        if steps and steps[0].get("tool", "").startswith("phrases."):
            return                                              # managing shortcuts is not itself something to learn
        one = steps[0] if len(steps) == 1 else None
        tool = one["tool"] if one else ""
        args = json.dumps(one.get("args") or {}, sort_keys=True, default=str) if one else ""
        self.db.run("INSERT INTO phrase_log(ts,key,text,tool,args,ok,path,secs) VALUES(?,?,?,?,?,?,?,?)",
                    (self.now(), key, redact(text)[:200], tool, args, 1 if ok else 0, path, secs))
        self.db.run("DELETE FROM phrase_log WHERE ts<?", (self.now() - 90 * 86400,))
        if ok and one and one.get("ok") and path == "model":      # (things that are already instant don't need a shortcut)
            self.last = {"key": key, "text": redact(text)[:200], "tool": tool, "args": json.loads(args), "path": path}
        else:
            self.last = None
        if path == "shortcut":
            self.db.run("UPDATE shortcuts SET uses=uses+1 WHERE key=?", (key,))

    # ---- shortcuts
    def match(self, text: str) -> dict | None:
        if not self._on():
            return None
        row = self.db.one("SELECT tool, args FROM shortcuts WHERE key=?", (norm(text),))
        if not row:
            return None
        try:
            return {"tool": row["tool"], "args": json.loads(row["args"] or "{}"), "say": ""}
        except ValueError:
            return None

    def candidates(self, min_repeats: int | None = None) -> list[dict]:
        n = min_repeats or self.MIN_REPEATS
        rows = self.db.query("SELECT key, tool, args, count(*) AS n, max(text) AS text, avg(secs) AS secs, max(ts) AS last FROM phrase_log "
                             "WHERE ok=1 AND tool!='' AND path='model' AND ts>? GROUP BY key, tool, args HAVING n>=? ORDER BY n DESC", (self.now() - 60 * 86400, n))
        known = {r["key"] for r in self.db.query("SELECT key FROM shortcuts")}
        out = []
        for r in rows:
            if r["key"] in known:
                continue
            total = self.db.one("SELECT count(*) AS n FROM phrase_log WHERE key=?", (r["key"],))["n"]
            if total != r["n"]:                                      # said it sometimes with a different outcome: not a stable shortcut
                continue
            out.append({"key": r["key"], "text": r["text"], "tool": r["tool"], "args": json.loads(r["args"] or "{}"), "times": r["n"], "secs": round(r["secs"] or 0, 1)})
        return out

    def learn(self, phrase: str = "", registry=None) -> str:
        if phrase:
            key = norm(phrase)
            cand = next((c for c in self.candidates(1) if c["key"] == key), None)
            if not cand:
                raise ValueError(f"I haven't seen you say '{phrase}' succeed with a single action yet, so I don't know what it should do.")
        elif self.last:
            cand = {**self.last, "times": 1}
        else:
            cands = self.candidates()
            if not cands:
                raise ValueError("Nothing to learn yet: say a request that works first, then 'learn that'.")
            cand = cands[0]
        if registry is not None and cand["tool"] not in registry.names():
            raise ValueError(f"The tool {cand['tool']} isn't available any more.")
        if self.db.one("SELECT count(*) AS n FROM shortcuts")["n"] >= self.MAX_SHORTCUTS:
            raise ValueError("You've reached the shortcut limit - forget a few first.")
        if self.db.one("SELECT 1 AS x FROM shortcuts WHERE key=?", (cand["key"],)):
            return f"'{cand['text']}' is already an instant command."
        self.db.run("INSERT INTO shortcuts(key,text,tool,args,created) VALUES(?,?,?,?,?)",
                    (cand["key"], cand["text"], cand["tool"], json.dumps(cand["args"], sort_keys=True, default=str), self.now()))
        return f"Learned. From now on '{cand['text']}' runs {cand['tool']} instantly, without waiting for the model. (Risky actions still ask first.)"

    def list(self) -> str:
        rows = self.db.query("SELECT * FROM shortcuts ORDER BY uses DESC, created DESC")
        if not rows:
            return "No learned shortcuts yet. Say 'learn that' right after something works, or ask 'what shortcuts could you learn'."
        return "\n".join(f"- \"{r['text']}\" -> {r['tool']}  (used {r['uses']}x)" for r in rows)

    def forget(self, phrase: str) -> str:
        if str(phrase).strip().lower() in ("all", "everything"):
            n = self.db.run("DELETE FROM shortcuts")
            return f"Forgot {n} shortcut(s)."
        n = self.db.run("DELETE FROM shortcuts WHERE key=?", (norm(phrase),))
        return "Forgot it." if n else f"No shortcut for '{phrase}'."

    def clear_history(self) -> str:
        n = self.db.run("DELETE FROM phrase_log")
        self.last = None
        return f"Deleted {n} remembered request(s). Learned shortcuts are kept."

    def suggest_text(self) -> str:
        cands = self.candidates()
        if not cands:
            return "Nothing to suggest yet - I suggest a shortcut when you've asked the same thing 3 times and it needed the AI model each time."
        return "Things you say a lot that I could make instant:\n" + "\n".join(
            f"- \"{c['text']}\" ({c['times']}x, ~{c['secs']}s each) -> {c['tool']}" for c in cands[:6]) + "\nSay 'learn that' after one of them, or 'learn the shortcut <phrase>'."

    def hint(self) -> str:
        c = self.candidates()
        return f"You've said \"{c[0]['text']}\" {c[0]['times']} times and it took the model each time. Say \"learn the shortcut {c[0]['text']}\" to make it instant." if c else ""
