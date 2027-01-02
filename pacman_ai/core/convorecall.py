"""Recall past conversations with Pakman ("what did we talk about yesterday?", "what did I ask you to do earlier?").

Reads the Assistant page's own transcript file (conversations.json) read-only. Nothing is indexed elsewhere or sent anywhere.
Pakman's replies can contain web text, so callers mark the output untrusted."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from .. import paths

STOP = set("a an the and or to of in on at for with what did we do you i me my about talk talked ask asked say said was were is "
           "are it that this earlier today yesterday".split())


def _file() -> Path:
    return paths.home() / "conversations.json"


def load(path: Path | None = None) -> list[dict]:
    """[{title, messages:[{who, text, ts}]}] - empty if there is no transcript or it is damaged (never fatal)."""
    try:
        d = json.loads(Path(path or _file()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for c in d.get("convs", []) if isinstance(d, dict) else []:
        if not isinstance(c, dict):
            continue
        msgs = [m for m in c.get("messages") or [] if isinstance(m, dict) and isinstance(m.get("text"), str)
                and m.get("who") in ("you", "pacman", "pakman")]
        out.append({"title": str(c.get("title") or "Conversation")[:80], "messages": msgs})
    return out


def window(when: str, now: float | None = None) -> tuple[float, float]:
    """(start, end) epoch seconds for 'today', 'yesterday', 'this week', 'last week', 'N days', 'earlier'/'' (= last 7 days)."""
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    w = str(when or "").strip().lower()
    if w in ("today", "earlier", "earlier today", "this morning", "this afternoon"):
        return today.timestamp(), now
    if w == "yesterday":
        return (today - timedelta(days=1)).timestamp(), today.timestamp()
    if w in ("this week",):
        return (today - timedelta(days=today.weekday())).timestamp(), now
    if w in ("last week",):
        start = today - timedelta(days=today.weekday() + 7)
        return start.timestamp(), (start + timedelta(days=7)).timestamp()
    m = re.match(r"(?:last |past )?(\d{1,3}) days?$", w)
    if m:
        return (today - timedelta(days=int(m.group(1)))).timestamp(), now
    return now - 7 * 86400, now


def recall(query: str = "", when: str = "", who: str = "", path: Path | None = None, now: float | None = None, limit: int = 12) -> str:
    """Matching messages, newest first, with day/time and conversation title. `who` = 'you' to list only what the user said."""
    start, end = window(when, now)
    words = [w for w in re.findall(r"[a-z0-9]{3,}", str(query or "").lower()) if w not in STOP]
    hits, seen = [], set()
    for c in load(path):
        msgs = c["messages"]
        for i, m in enumerate(msgs):
            ts = float(m.get("ts") or 0)
            if not (start <= ts <= end):
                continue
            if who == "you" and m["who"] != "you":
                continue
            low = m["text"].lower()
            if words and not all(w in low for w in words):
                continue
            for k in (i, i + 1) if (words and m["who"] == "you" and who != "you") else (i,):   # a matching question brings its answer
                if k < len(msgs) and (id(c), k) not in seen and (k == i or msgs[k]["who"] != "you"):
                    seen.add((id(c), k))
                    hits.append((float(msgs[k].get("ts") or 0), c["title"], msgs[k]))
    if not hits:
        span = f" {when}" if when else " in the last 7 days"
        about = f" about '{query}'" if words else ""
        return f"I don't find anything we said{about}{span}."
    hits.sort(key=lambda h: -h[0])
    lines = []
    for ts, title, m in hits[:limit]:
        who_ = "You" if m["who"] == "you" else "Pakman"
        text = re.sub(r"\s+", " ", m["text"]).strip()
        lines.append(f"- {datetime.fromtimestamp(ts):%a %d %b %H:%M} [{title}] {who_}: {text[:240]}{'...' if len(text) > 240 else ''}")
    more = f"\n(and {len(hits) - limit} more)" if len(hits) > limit else ""
    return "\n".join(lines) + more


def last_session(path: Path | None = None, now: float | None = None, n: int = 6) -> str:
    """'Pick up where we left off': the end of the most recent conversation from before the last 30 minutes."""
    now = time.time() if now is None else now
    best = None
    for c in load(path):
        old = [m for m in c["messages"] if float(m.get("ts") or 0) < now - 1800]
        if old and (best is None or float(old[-1].get("ts") or 0) > float(best[1][-1].get("ts") or 0)):
            best = (c["title"], old)
    if not best:
        return "I don't have an earlier conversation to pick up from."
    title, msgs = best
    lines = [f"Last time ({datetime.fromtimestamp(float(msgs[-1].get('ts') or 0)):%a %d %b %H:%M}, \"{title}\"):"]
    for m in msgs[-n:]:
        text = re.sub(r"\s+", " ", m["text"]).strip()
        lines.append(f"- {'You' if m['who'] == 'you' else 'Pakman'}: {text[:240]}{'...' if len(text) > 240 else ''}")
    return "\n".join(lines)
