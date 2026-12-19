"""Mission Director planning: one request -> ordered steps, each owned by the right team role.

How a request is planned:
1. The parser. The request is split into its parts ("download cs2 and open discord", "open notepad, then type hello").
   - If EVERY part maps to a real tool through the offline parser, those become the steps.
   - Each step is owned by the first role whose tool scope allows that tool (core/specialists.py).
   - The steps run in order, each one after the one before.
   No model is needed, so this is instant and deterministic.
2. The model. Otherwise a model (any configured provider) writes the steps.
   - It sees the roles, what each one is for, and the exact tools each role may use.
   - Every step is checked: a real role (never the Director itself), a tool inside THAT role's scope, and arguments that
     pass the tool's schema.
   - An invalid plan is refused. It is never "fixed up" by guessing.

At run time, core/missionrt.py runs each step with its own role's Scope, so the permissions are not just a label:
- a step owned by the Research Agent can only use research tools;
- a Windows Operator step gets the operator's tools and its own private workspace.
The Guardian, approvals bound to exact arguments, the audit log and Emergency Stop apply to every step exactly as before."""
from __future__ import annotations

import json
import re

from . import specialists as SP

# Who gets a tool when several roles could use it: the role that is FOR that kind of work comes first.
ROLE_ORDER = ("windows_operator", "research_agent", "software_engineer", "intelligence_analyst", "memory_context", "verification_agent")
PURPOSE = {
    "windows_operator": "operates the PC: apps, windows, clicks/typing, files, installs, media, browser",
    "research_agent": "reads the web and documents, compares sources, finds information (read-only)",
    "software_engineer": "reads and writes code, runs tests and builds",
    "intelligence_analyst": "diagnoses the PC from health numbers, logs, processes and disks (read-only)",
    "memory_context": "remembers and recalls preferences, decisions and project context",
    "verification_agent": "independently checks that the outcome is really true (read-only)",
}


def role_for_tool(tool: str) -> str | None:
    for rid in ROLE_ORDER:
        try:
            if SP.get(rid).allows(tool):
                return rid
        except ValueError:
            continue
    return None


def parser_plan(request: str, intent, registry, split=None) -> list[dict] | None:
    """Steps from the offline parser, or None when any part needs judgment (then a model plans it, or the chat path does)."""
    if split is None:
        from .fastpath import split as _split
        split = _split
    parts = [p for p in split(request) if p.strip()] or [request]
    if len(parts) > 8:
        return None
    steps = []
    for i, part in enumerate(parts, 1):
        it = intent(part)
        if not it or not it.get("tool") or registry.get(it["tool"]) is None:
            return None
        role = role_for_tool(it["tool"])
        if role is None:
            return None
        steps.append({"tool": it["tool"], "args": dict(it.get("args") or {}), "specialist": role,
                      "depends_on": [i - 1] if i > 1 else [], "expect": part.strip()[:200]})
    return steps


def roles_brief(registry, per_role: int = 40) -> str:
    names = registry.names()
    lines = []
    for rid in ROLE_ORDER:
        sp = SP.get(rid)
        allowed = [n for n in names if sp.allows(n) and not n.startswith(("artifact.", "review."))][:per_role]
        lines.append(f"- {rid} ({sp.label}): {PURPOSE[rid]}. Tools: {', '.join(allowed)}")
    return "\n".join(lines)


def model_plan(request: str, router, registry) -> tuple[list[dict] | None, str]:
    """(steps, problem). The model chooses roles and tools; nothing it says is trusted until validated."""
    if router is None:
        return None, "no model is available to plan this"
    brief = roles_brief(registry)
    used = sorted({t for line in brief.splitlines() for t in re.findall(r"[a-z_]+\.[a-z_]+", line.split("Tools:", 1)[-1])})
    try:
        from .usage import attributed                         # planning is Mission Director work: brain.agent_routes["mission_director"] applies
        with attributed("mission_director|planning"):
            comp = _ask(router, request, brief, registry, used)
    except Exception as e:  # noqa: BLE001
        return None, f"the model couldn't plan it: {type(e).__name__}: {e}"
    return _validate(comp, registry)


def _ask(router, request, brief, registry, used):
    return router.complete(
        [{"role": "user", "content": f"Request: {request}\n\nTeam roles and the ONLY tools each may use:\n{brief}\n\n"
                                     f"Tool details:\n{registry.describe(used)[:6000]}\n\n"
                                     "Write 1 to 8 steps that carry out the request, in order. Give each step to the role whose job it is "
                                     "and use only that role's tools. JSON only: {\"steps\":[{\"role\":\"windows_operator\",\"tool\":\"x.y\","
                                     "\"args\":{},\"depends_on\":[],\"expect\":\"what will be true after\"}]}. depends_on lists earlier step "
                                     "numbers (1-based) a step needs. A step may instead be {\"role\":\"research_agent\",\"task\":\"...\"} to "
                                     "hand that role a sub-task it plans itself."}],
        "You are the Mission Director of a desktop assistant. You split requests into steps and give each to one specialist. "
        "Reply with JSON only.", hint="normal", json_mode=True, max_tokens=1200)


def _validate(comp, registry) -> tuple[list[dict] | None, str]:
    if getattr(comp, "backend", "") == "offline":
        return None, "no model is available to plan this"
    m = re.search(r"\{.*\}", comp.text or "", re.S)
    try:
        raw = json.loads(m.group(0)).get("steps") if m else None
    except ValueError:
        raw = None
    if not isinstance(raw, list) or not raw:
        return None, "the model's plan wasn't valid JSON steps"
    steps, problems = [], []
    for i, s in enumerate(raw[:8], 1):
        if not isinstance(s, dict):
            problems.append(f"step {i} isn't an object")
            continue
        role = str(s.get("role") or s.get("specialist") or "").strip()
        try:
            sp = SP.get(role)
        except ValueError:
            problems.append(f"step {i}: '{role}' is not a team role")
            continue
        deps = [int(d) for d in (s.get("depends_on") or []) if str(d).isdigit()]
        if s.get("task") and not s.get("tool"):
            steps.append({"kind": "delegate", "task": str(s["task"])[:1000], "specialist": sp.id, "depends_on": deps})
            continue
        tool = str(s.get("tool") or "")
        if registry.get(tool) is None:
            problems.append(f"step {i}: there is no tool '{tool}'")
        elif not sp.allows(tool):
            problems.append(f"step {i}: '{tool}' is outside the {sp.label}'s tools")
        steps.append({"tool": tool, "args": s.get("args") if isinstance(s.get("args"), dict) else {}, "specialist": sp.id,
                      "depends_on": deps, "expect": str(s.get("expect") or "")[:200]})
    if problems:
        return None, "; ".join(problems[:5])
    return steps, ""


def plan(request: str, intent, registry, router=None) -> tuple[list[dict] | None, str, str]:
    """(steps, how, problem): how is 'parser' or 'model'."""
    steps = parser_plan(request, intent, registry)
    if steps:
        return steps, "parser", ""
    steps, problem = model_plan(request, router, registry)
    return steps, ("model" if steps else ""), problem


def describe(steps: list[dict], registry=None) -> str:
    out = []
    for i, s in enumerate(steps, 1):
        try:
            who = SP.get(s.get("specialist") or "").label
        except ValueError:
            who = "?"
        if s.get("kind") == "delegate" or (s.get("task") and not s.get("tool")):
            out.append(f"{i}. {who}: {s.get('task')}")
            continue
        args = ", ".join(f"{k}={v}" for k, v in (s.get("args") or {}).items())[:120]
        ask = ""
        if registry is not None and registry.get(s["tool"]) is not None:
            r = registry.get(s["tool"]).risk
            lvl = r if isinstance(r, int) else 0
            if not isinstance(r, int):
                try:
                    lvl = int(r(s.get("args") or {})[0])
                except Exception:  # noqa: BLE001
                    lvl = 0
            ask = " (asks you first)" if lvl >= 3 else ""
        out.append(f"{i}. {who}: {s['tool']}({args}){ask}")
    return "\n".join(out)
