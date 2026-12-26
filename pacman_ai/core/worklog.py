"""What actually happened in a chat turn, in Pakman's own words, not the model's (blueprint 13).

When a chat request ran two or more actions and at least one of them did not work, the reply ends with a short line that
separates what was done AND checked, what was done but not independently checked, and what didn't work - taken from the
tool results and verification checks themselves. The model's prose can gloss over a failure; this line can't.
Read-only lookups (risk 0) are left out, and when the same action was tried again, its last attempt counts."""
from __future__ import annotations

from ..util import short

PREFIX = "What actually happened - "


def _risk(registry, tool: str, args: dict) -> int:
    t = registry.get(tool) if registry is not None else None
    if t is None:
        return 2
    r = t.risk
    if callable(r):
        try:
            r = r(args or {})
        except Exception:  # noqa: BLE001 - can't tell: treat as an action
            return 2
    if isinstance(r, tuple):
        r = r[0]
    try:
        return int(r)
    except (TypeError, ValueError):
        return 2


def ledger(steps: list[dict], registry=None) -> str:
    """'' unless 2+ distinct actions ran and at least one didn't work. Otherwise one plain line (no argument values)."""
    last: dict[tuple, dict] = {}
    for s in steps or []:
        tool = str(s.get("tool") or "")
        if not tool or _risk(registry, tool, s.get("args") or {}) < 1:
            continue
        try:
            key = (tool, repr(sorted((s.get("args") or {}).items())))
        except TypeError:
            key = (tool, repr(s.get("args")))
        last.pop(key, None)
        last[key] = s                                          # a retry replaces the earlier attempt, order = last attempt
    actions = list(last.values())
    if len(actions) < 2 or all(a.get("ok") for a in actions):
        return ""
    checked = [a["tool"] for a in actions if a.get("ok") and a.get("verified") is True]
    unchecked = [a["tool"] for a in actions if a.get("ok") and a.get("verified") is not True]
    failed = [f"{a['tool']} ({short(str(a.get('summary') or 'failed').splitlines()[0], 80)})" for a in actions if not a.get("ok")]
    parts = []
    if checked:
        parts.append("done and checked: " + ", ".join(checked))
    if unchecked:
        parts.append("done, not independently checked: " + ", ".join(unchecked))
    parts.append("didn't work: " + "; ".join(failed))
    return PREFIX + " | ".join(parts) + "."


def spoken(text: str) -> str:
    """For the voice: the ledger line becomes one short sentence (tool names are for the screen, not for reading aloud)."""
    t = str(text or "")
    i = t.find(PREFIX)
    if i < 0:
        return t
    line = t[i:].split("\n", 1)[0]
    say = "Some of that didn't work; the details are on screen."
    return (t[:i] + say + t[i + len(line):]).strip()
