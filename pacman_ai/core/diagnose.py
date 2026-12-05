"""Why was that slow? Why was that wrong? What did you hear?

Every request leaves a small record (what was heard, how it was cleaned up, which route it took, which tools ran, how long each part took,
what was adjusted). `explain()` turns the latest one into plain reasons you can act on. Kept in memory only (last 200), never written to disk,
and secrets are redacted."""
from __future__ import annotations

import threading
import time
from collections import deque

from ..util import redact, short


class Diagnostics:
    def __init__(self, size: int = 200, now=time.time):
        self.items: deque = deque(maxlen=size)
        self.now = now
        self._pending: dict[str, dict] = {}
        self._lock = threading.Lock()

    # ---- recording
    def heard(self, raw: str, cleaned: str, **extra) -> None:
        """Called by the voice layer: what the microphone transcribed vs what was actually asked."""
        with self._lock:
            self._pending[(cleaned or "").strip().lower()] = {"raw": redact(raw or ""), "cleaned": redact(cleaned or ""), **extra}
            if len(self._pending) > 20:
                self._pending.pop(next(iter(self._pending)))

    def add(self, **entry) -> None:
        prompt = str(entry.get("prompt", ""))
        if any(s.get("tool", "").startswith(("diag.",)) for s in entry.get("steps", [])):
            return                                         # asking "why was that slow" must not become "that"
        with self._lock:
            extra = self._pending.pop(prompt.strip().lower(), None) or self._pending.pop(str(entry.get("original", "")).strip().lower(), None)
        entry["ts"] = self.now()
        entry["prompt"] = redact(prompt)
        if extra:
            entry.update({"heard": extra.get("raw", ""), **{k: v for k, v in extra.items() if k not in ("raw", "cleaned")}})
        entry["answer"] = short(redact(str(entry.get("answer", ""))), 400)
        self.items.append(entry)

    def last(self, n: int = 1) -> list[dict]:
        return list(self.items)[-n:][::-1]

    # ---- explaining
    @staticmethod
    def reasons(e: dict) -> tuple[list[str], list[str]]:
        """(what happened, what could be better)"""
        what, fix = [], []
        path, secs = e.get("path", ""), float(e.get("secs", 0) or 0)
        steps = e.get("steps") or []
        heard, prompt = e.get("heard", ""), e.get("prompt", "")
        if heard and heard.strip().lower() != prompt.strip().lower():
            what.append(f"I heard \"{heard}\" and cleaned it up to \"{prompt}\".")
        else:
            what.append(f"I heard \"{prompt}\".")
        if e.get("rewritten"):
            what.append(f"I read that as \"{e['rewritten']}\" using what we were just talking about ({e.get('rule', 'follow-up')}).")
        route = {"fast": "an instant rule (no model needed)", "shortcut": "a shortcut you taught me (no model needed)",
                 "carry": "your follow-up (no model needed)", "model": f"the AI model ({e.get('backend') or 'unknown'})"}.get(path, path or "an unknown route")
        what.append(f"I handled it with {route} in {secs:.1f}s.")
        for s in steps[:5]:
            what.append(f"{'Ran' if s.get('ok') else 'FAILED'}: {s.get('tool')} {short(str(s.get('args') or ''), 70)}" + ("" if s.get("ok") else f" -> {short(s.get('summary', ''), 90)}"))
        if not steps and path == "model":
            what.append("I answered from the model without running any tool.")
        for note in e.get("notes", []) or []:
            what.append(note)
        if e.get("mood") and e["mood"] != "neutral":
            what.append(f"I adjusted my tone because you sounded {e['mood']}.")
        # slow?
        build, llm, calls, slow1 = float(e.get("build", 0) or 0), float(e.get("llm", 0) or 0), int(e.get("calls", 0) or 0), float(e.get("slowest", 0) or 0)
        if secs > 4:
            if build > 1.5:
                fix.append(f"Gathering context took {build:.1f}s (memory and document search). Lowering brain.context_chars makes this part faster.")
            if calls >= 3:
                fix.append(f"The model was asked {calls} times ({llm:.1f}s total) because the task needed several steps. Normal for multi-step work; a saved routine (protocol) would be faster.")
            if slow1 > 8:
                fix.append(f"One model call alone took {slow1:.1f}s - that's the model/hardware. Say 'hardware check' to see whether a smaller/faster model fits this PC.")
            if path == "model" and steps and len(steps) == 1 and steps[0].get("ok"):
                fix.append("This was a single action the model had to think about. Say 'learn that' and next time it will be instant.")
            if not fix and secs > 4:
                fix.append("Nothing obviously wrong; try 'speed report' to see where time goes on average.")
        # wrong?
        failed = [s for s in steps if not s.get("ok")]
        if failed:
            fix.append(f"{len(failed)} step(s) failed - the reason is above. If it was a permission or missing program, say 'fix it' or 'self-audit'.")
        if e.get("unverified"):
            fix.append("The result of an action couldn't be confirmed, so I told you so rather than claim it worked.")
        if path == "model" and not steps and len(prompt.split()) <= 4 and not str(e.get("answer", "")).strip():
            fix.append("I had no clear command for that. Try a fuller sentence, or teach me with 'learn the shortcut ...'.")
        if e.get("source") == "voice" and (failed or (path == "model" and not steps)):
            fix.append("If I misheard you, run 'pacman-ai voice-tune' (sets the mic level) or say it a little slower.")
        if e.get("stopped"):
            what.append("You stopped me before I finished.")
        return what, fix

    def explain(self, which: str = "last") -> str:
        items = list(self.items)
        if not items:
            return "I haven't handled any requests yet this session, so there's nothing to explain."
        if which == "slow":
            e = max(items[-30:], key=lambda x: x.get("secs", 0))
        else:
            e = items[-1]
        what, fix = self.reasons(e)
        out = "\n".join(what)
        if fix:
            out += "\nWhat could be better:\n" + "\n".join("- " + f for f in fix)
        else:
            out += "\nNothing looks wrong with it."
        return out

    def summary(self, n: int = 8) -> str:
        rows = list(self.items)[-n:][::-1]
        if not rows:
            return "Nothing handled yet this session."
        return "\n".join(f"{time.strftime('%H:%M:%S', time.localtime(e['ts']))}  {e.get('path', '?'):8} {e.get('secs', 0):5.1f}s  {'ok ' if e.get('ok', True) else 'BAD'} {short(e.get('prompt', ''), 50)}" for e in rows)
