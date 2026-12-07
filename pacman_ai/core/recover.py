"""Recovery from invalid model output.

Small local models often almost-follow the JSON protocol: trailing commas, single quotes, a missing brace, <think>
blocks, "tool: x args: {...}" prose, or different key names ("action", "function", "arguments"). Instead of burning a
retry on every one of those, `parse_action` repairs what it safely can and normalises it to Pakman's protocol:

    {"tool": str, "args": dict, "say": str}   or   {"final": str}

`repair_prompt` builds a targeted correction message for the cases that still fail."""
from __future__ import annotations

import ast
import json
import re

THINK = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.S | re.I)
TOOL_KEYS = ("tool", "tool_name", "name", "function", "action", "command")
ARG_KEYS = ("args", "arguments", "parameters", "params", "input", "tool_input")
FINAL_KEYS = ("final", "answer", "response", "reply", "message", "result")


def strip_think(text: str) -> str:
    text = THINK.sub("", text or "")
    if "<think" in text.lower() and "</think" not in text.lower():     # unterminated reasoning block
        text = re.split(r"<think(?:ing)?>", text, flags=re.I)[0]
    return text.strip()


def _balanced(text: str) -> str | None:
    """First {...} block, closing any braces/quotes left open (a truncated reply)."""
    start = text.find("{")
    if start == -1:
        return None
    depth, in_str, esc, out = 0, False, False, []
    for ch in text[start:]:
        out.append(ch)
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return "".join(out)
    if in_str:
        out.append('"')
    out.append("}" * max(depth, 0))
    return "".join(out)


def _loads(blob: str) -> dict | None:
    candidates = [blob,
                  re.sub(r",\s*([}\]])", r"\1", blob),                           # trailing commas
                  re.sub(r"(?<![\w\"])'([^'\n]*)'(?=\s*[:,}\]])", r'"\1"', blob)]  # single-quoted strings
    for c in candidates:
        try:
            obj = json.loads(c)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        try:
            obj = ast.literal_eval(c)                                             # python-style dict
            if isinstance(obj, dict):
                return obj
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            pass
    return None


def normalize_action(obj: dict) -> dict | None:
    """Map near-miss key names onto the protocol; None if it is neither a tool call nor a final answer."""
    if not isinstance(obj, dict):
        return None
    if "final" in obj:
        return {"final": str(obj["final"])}
    # {"tool": {"name": "x", "args": {...}}}
    t = next((obj[k] for k in TOOL_KEYS if k in obj), None)
    args = next((obj[k] for k in ARG_KEYS if k in obj), None)
    if isinstance(t, dict):
        args = args if args is not None else next((t[k] for k in ARG_KEYS if k in t), None)
        t = next((t[k] for k in TOOL_KEYS if k in t), None)
    if isinstance(t, str) and t.strip():
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        out = {"tool": t.strip().replace("__", "."), "args": args if isinstance(args, dict) else {}}
        if obj.get("say"):
            out["say"] = str(obj["say"])
        return out
    for k in FINAL_KEYS:
        if isinstance(obj.get(k), str):
            return {"final": obj[k]}
    return None


PROSE_CALL = re.compile(r"(?:tool|use|call(?:ing)?)\s*[:=]?\s*[`\"']?([a-z][a-z0-9_]*\.[a-z][a-z0-9_.]*)[`\"']?\s*(?:args|arguments|with)?\s*[:=]?\s*(\{.*\})?",
                        re.I | re.S)


def parse_action(text: str) -> tuple[dict | None, str]:
    """Returns (action, how) where how is 'clean' | 'repaired' | 'prose' | 'none'."""
    text = strip_think(text)
    if not text:
        return None, "none"
    from .orchestrator import extract_json          # local import: orchestrator imports this module
    obj = extract_json(text)
    act = normalize_action(obj) if obj else None
    if act:
        return act, "clean" if obj.get("tool") or "final" in obj else "repaired"
    blob = _balanced(text)
    if blob:
        obj = _loads(blob)
        act = normalize_action(obj) if obj else None
        if act:
            return act, "repaired"
    m = PROSE_CALL.search(text)
    if m:
        args = _loads(_balanced(m.group(2)) or "") if m.group(2) else {}
        return {"tool": m.group(1), "args": args or {}}, "prose"
    return None, "none"


def repair_prompt(bad: str, known_tools: list[str] | None = None) -> str:
    bad = strip_think(bad)
    hint = ""
    if not bad:
        hint = "Your reply was empty. "
    elif "{" not in bad:
        hint = "Your reply was plain text. "
    elif bad.count("{") != bad.count("}"):
        hint = "Your JSON had unbalanced braces. "
    else:
        hint = "Your JSON was invalid or had unexpected keys. "
    ex = known_tools[0] if known_tools else "fs.list"
    return (hint + 'Reply with exactly ONE JSON object and nothing else: '
            f'{{"tool": "{ex}", "args": {{...}}}} to act, or {{"final": "your answer"}} to finish.')
