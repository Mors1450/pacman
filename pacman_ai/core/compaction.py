"""Context compaction (blueprint 321, with 5 and 281): what falls out of the recent-message window is SUMMARISED, not
forgotten.

The live history keeps the last 24 messages. Before this module, older ones were thrown away, and the prompt budget cut more
on long turns, so a long conversation lost what was asked at the start, including after a restart.

Now the dropped messages are folded into a rolling summary that goes into the prompt as "EARLIER IN THIS CONVERSATION".
- The summary is EXTRACTIVE, built from the messages themselves:
  - what the user asked;
  - the first line of each answer;
  - any line with a concrete fact: paths, links, mission and step numbers, versions, sizes, "saved/installed/created ...".
- It needs no model, costs nothing and is deterministic, so the same saved transcript rebuilds the same summary after a restart.
- Secrets are redacted (util.redact) before anything is kept.
- The summary is capped; when full, the oldest plain lines go first and concrete-fact lines are kept longest."""
from __future__ import annotations

import re

from ..util import redact

MAX_CHARS = 1600
_FACT = re.compile(r"[A-Za-z]:\\|\\\\|https?://|\bmission #?\d+|\bstep \d+|\bv?\d+\.\d+(?:\.\d+)?\b|\b\d+(?:\.\d+)?\s?(?:GB|MB|KB|%|ms|s)\b|"
                   r"\b(?:saved|installed|uninstalled|created|deleted|moved|renamed|opened|sent|scheduled|remembered|decided|chose|agreed)\b",
                   re.I)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def _first_sentence(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"\[\[image:[^\]]+\]\]", "", text or "")).strip()
    first = _SENT.split(text, maxsplit=1)[0] if text else ""
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def digest(message: dict) -> list[str]:
    """The lines worth keeping from one message, already redacted. Concrete-fact lines are marked with '•'."""
    role, text = message.get("role"), redact(str(message.get("content") or ""))
    if not text.strip():
        return []
    if role == "user":
        return [f"User asked: {_first_sentence(text, 160)}"]
    out = [f"Pakman: {_first_sentence(text, 160)}"]
    for line in re.split(r"[\r\n]+", text)[1:]:
        line = re.sub(r"\s+", " ", line).strip(" -*#>")
        if line and _FACT.search(line) and len(out) < 4:
            out.append("• " + (line if len(line) <= 180 else line[:179] + "…"))
    return out


def fold(summary: str, messages: list[dict], max_chars: int = MAX_CHARS) -> str:
    """Add the digests of `messages` (oldest first) to `summary` and keep it under max_chars."""
    lines = [ln for ln in (summary or "").splitlines() if ln.strip()]
    for m in messages:
        for ln in digest(m):
            if not lines or lines[-1] != ln:
                lines.append(ln)
    while lines and sum(len(x) + 1 for x in lines) > max_chars:
        plain = next((i for i, x in enumerate(lines) if not x.startswith("•")), None)
        lines.pop(plain if plain is not None else 0)          # the oldest plain line goes first; facts are kept longest
    return "\n".join(lines)


def section(summary: str, folded: int) -> str:
    if not summary.strip():
        return ""
    return (f"EARLIER IN THIS CONVERSATION (compressed summary of {folded} older message(s) that no longer fit; it may be incomplete - "
            "ask the user if a detail matters):\n" + summary)
