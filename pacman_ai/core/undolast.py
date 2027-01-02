"""'Undo that': reverse the LAST thing Pakman changed, if it can be reversed - from the audit log, never from a guess.

The newest successful changing tool call (within the last half hour) is looked up in the tamper-evident audit log and mapped
to the tool that really reverses it. Anything without a real reverse is said plainly ('I can't undo X automatically') - Pakman
never pretends. The reverse runs as its own tool, so Guardian judges it at its own risk."""
from __future__ import annotations

import time

WINDOW_SECS = 1800
# tools that only look or report: skipped when finding 'the last thing Pakman did'
_READS = ("read", "list", "show", "status", "get", "search", "find", "info", "size", "now", "time", "explain", "report",
          "diff", "changes", "recent", "newest", "latest", "diagnose", "check", "selection", "trash_list", "zip_list", "view",
          "due", "all", "left", "capture", "sample", "ip", "today", "weather", "processes", "usage", "health")
_SKIP = {"undo.last", "abilities.list", "chat", "voice.read_last", "clipboard.get"}


def _is_read(tool: str) -> bool:
    last = tool.rsplit(".", 1)[-1]
    return any(last == r or last.startswith(r + "_") or last.endswith("_" + r) for r in _READS)


def reverse_of(tool: str, args: dict) -> tuple[str, dict] | None:
    """The tool call that reverses `tool(args)`, or None when nothing real can."""
    a = dict(args or {})
    if tool == "fs.delete":
        name = str(a.get("path") or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        return "fs.restore", ({"name": name} if name and "[" not in name else {})
    if tool in ("files.organize", "files.move_kind"):
        return ("files.organize_undo", {}) if tool == "files.organize" else None
    if tool == "fs.bulk_rename":
        return "fs.undo_rename", {}
    if tool == "code.build":
        return "code.undo", {"id": "last"}
    if tool == "system.theme" and str(a.get("mode", "")).lower() in ("dark", "light"):
        return "system.theme", {"mode": "light" if str(a["mode"]).lower() == "dark" else "dark"}
    if tool in ("app.type", "app.paste"):
        w = str(a.get("window") or a.get("app") or "")
        return "app.key", {"combo": "ctrl+z", **({"window": w} if w else {})}
    if tool == "xfer.copy" and str(a.get("dest", "")).lower().startswith("window:"):
        return "app.key", {"combo": "ctrl+z", "window": str(a["dest"]).split(":", 1)[1].strip()}
    if tool.startswith("display.") and tool != "display.undo" and not _is_read(tool):
        return "display.undo", {}
    if tool == "system.volume" and str(a.get("action", "")).lower() == "mute":
        return "system.volume", {"action": "unmute"}
    if tool == "system.volume" and str(a.get("action", "")).lower() == "unmute":
        return "system.volume", {"action": "mute"}
    return None


def last_change(entries: list[dict], now: float | None = None, window: float = WINDOW_SECS) -> dict | None:
    """The newest SUCCESSFUL changing tool call in audit entries (oldest first): {'tool', 'args', 'ts'}. A call is paired with
    the next 'tool_result' for the same tool; a failed one changed nothing worth undoing."""
    now = time.time() if now is None else now
    calls: list[dict] = []
    undone = {round(float((e.get("data") or {}).get("ts") or 0), 3) for e in entries if e.get("kind") == "undone"}
    for e in entries:
        d = e.get("data") or {}
        if e.get("kind") == "tool_call":
            calls.append({"tool": d.get("tool", ""), "args": d.get("args") or {}, "ts": e.get("ts", 0), "ok": None})
        elif e.get("kind") == "tool_result":
            for c in reversed(calls):
                if c["tool"] == d.get("tool") and c["ok"] is None:
                    c["ok"] = bool(d.get("ok"))
                    break
    for c in reversed(calls):
        if now - float(c["ts"] or 0) > window:
            return None
        if c["tool"] in _SKIP or _is_read(c["tool"]) or c["ok"] is not True or round(float(c["ts"] or 0), 3) in undone:
            continue                                         # (an already-undone change: 'undo that' again goes one further back)
        return c
    return None


TYPING_UNDO_SECS = 120     # Ctrl+Z undoes the window's LATEST edit: after a couple of minutes that may be yours, not Pakman's


def plan(entries: list[dict], now: float | None = None) -> tuple[dict | None, tuple[str, dict] | None]:
    now = time.time() if now is None else now
    c = last_change(entries, now)
    rev = reverse_of(c["tool"], c["args"]) if c else None
    if rev and rev[0] == "app.key" and now - float(c["ts"] or 0) > TYPING_UNDO_SECS:
        rev = None
    return c, rev
