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


# Diagnosis tools go to the Intelligence Analyst first even though the Windows Operator may also read them.
ANALYST_FIRST = ("health.", "system.info", "system.cleanup", "disk.", "storage.", "security.", "perf.", "battery.", "network.status")


# The Memory Agent is read-only for everything it decides itself. It may SAVE only what the user literally said ("...and
# remember I prefer dark mode"): steps the parser built from the user's own words, flagged `user_words` by the runtime
# itself (owner decision 2026-12-20). Model-written plans and delegated runs can never carry that flag.
USER_WORDS_TOOLS = ("memory.add", "note.add")


def role_for_tool(tool: str) -> str | None:
    order = (("intelligence_analyst",) + ROLE_ORDER) if str(tool).startswith(ANALYST_FIRST) else ROLE_ORDER
    for rid in order:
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
    if len(parts) > 1:                                  # 'look up X on steam and tell me how much space it needs': the parts
        whole = intent(request)                         # lean on each other ('it'); the whole sentence may be one request
        if whole and whole.get("tool") and registry.get(whole["tool"]) is not None and not any(
                (intent(p) or {}).get("tool") for p in parts[1:]) and role_for_tool(whole["tool"]):
            return [{"tool": whole["tool"], "args": dict(whole.get("args") or {}), "specialist": role_for_tool(whole["tool"]),
                     "depends_on": [], "expect": request.strip()[:200]}]
    steps = []
    for i, part in enumerate(parts, 1):
        it = intent(part)
        if not it or not it.get("tool") or registry.get(it["tool"]) is None:
            return None
        role = role_for_tool(it["tool"])
        said = role is None and it["tool"] in USER_WORDS_TOOLS
        if said:
            role = "memory_context"
        if role is None:
            return None
        steps.append({"tool": it["tool"], "args": dict(it.get("args") or {}), "specialist": role,
                      "depends_on": [i - 1] if i > 1 else [], "expect": part.strip()[:200], **({"user_words": True} if said else {})})
    return steps


def signature(registry, name: str) -> str:
    """apps.find(name) / weather.get(when?) / app.open*(name, args?) - the EXACT argument names, '*' = changes things.
    Measured: with descriptions cut off at 6000 characters a 3B model guessed argument names (query vs name) and failed."""
    t = registry.get(name)
    if not t:
        return name
    gist = re.split(r"(?<=[a-z])[.(;:]\s|\s-\s|, e\.g\.", str(t.description or ""), maxsplit=1)[0].strip()[:45]
    # measured: from names alone both 3B and 7B models picked a Google search over apps.find - a few words of purpose fixes that
    return f"{name}{'*' if _changes(registry, name) else ''}({', '.join(t.params)}) - {gist}"


def roles_brief(registry, per_role: int = 150) -> str:
    names = registry.names()
    lines = []
    for rid in ROLE_ORDER:
        sp = SP.get(rid)
        allowed = [n for n in names if sp.allows(n) and not n.startswith(("artifact.", "review."))][:per_role]
        lines.append(f"- {rid} ({sp.label}): {PURPOSE[rid]}. Tools: {'; '.join(signature(registry, n) for n in allowed)}")
    return "\n".join(lines)


def _changes(registry, name: str) -> bool:
    """Does this tool change something (static risk >= 2, or a dynamic risk)? Shown to the model as '*'."""
    t = registry.get(name)
    r = getattr(t, "risk", 0)
    return callable(r) or (isinstance(r, int) and r >= 2)


def split_call(text: str) -> tuple[str, dict]:
    """'app.open*(name="notepad")' -> ('app.open', {'name': 'notepad'}). Small models copy the prompt's signature format into the
    tool field (measured on CI). Only the exact key=value literal form is read; anything else stays unparsed and is refused."""
    text = str(text or "").strip()
    m = re.fullmatch(r"([a-z_]+\.[a-z_]+)\*?\s*(?:\((.*)\))?", text, re.S)
    if not m:
        return text, {}
    args: dict = {}
    kv = r"""([a-z_]+)\s*=\s*('[^']*'|"[^"]*"|-?\d+(?:\.\d+)?|true|false)"""
    inner = (m.group(2) or "").strip()
    if inner and not re.fullmatch(rf"\s*{kv}(?:\s*,\s*{kv})*\s*", inner, re.I):
        return text, {}                                      # anything but a plain key=value list: refused as an unknown tool
    for k, v in re.findall(kv, inner, re.I):
        args[k] = v[1:-1] if v[:1] in "'\"" else (v.lower() == "true" if v.lower() in ("true", "false") else (float(v) if "." in v else int(v)))
    return m.group(1), args


def model_plan(request: str, router, registry) -> tuple[list[dict] | None, str]:
    """(steps, problem). The model chooses roles and tools; nothing it says is trusted until validated."""
    if router is None:
        return None, "no model is available to plan this"
    brief = roles_brief(registry)
    used: list[str] = []
    # Measured on CI with qwen2.5:3b (run 50534929498): small models pad plans to the maximum and add actions nobody asked for,
    # so the prompt now asks for the fewest steps and marks tools that change things.
    try:
        from .usage import attributed                         # planning is Mission Director work: brain.agent_routes["mission_director"] applies
        with attributed("mission_director|planning"):
            comp = _ask(router, request, brief, registry, used)
    except Exception as e:  # noqa: BLE001
        return None, f"the model couldn't plan it: {type(e).__name__}: {e}"
    return _validate(comp, registry)


def _ask(router, request, brief, registry, used):
    return router.complete(
        [{"role": "user", "content": f"Request: {request}\n\nTeam roles and the ONLY tools each may use, with their EXACT argument "
                                     f"names (? = optional):\n{brief}\n\n"
                                     "Write the FEWEST steps that do exactly what was asked - most requests need 1 to 3, never more than 8. "
                                     "Do NOT add anything the user didn't ask for: tools marked * change things (open, click, type, install, "
                                     "delete...) and may only be used when the request asks for that change; a request to check, find, show "
                                     "or tell uses only unmarked tools. Give each step to the role whose job it is and use only that role's "
                                     "tools. JSON only: {\"steps\":[{\"role\":\"windows_operator\",\"tool\":\"x.y\","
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
    except (ValueError, TypeError):
        raw = None
    if not isinstance(raw, list) or not raw:
        return None, "the model's plan wasn't valid JSON steps"
    if len(raw) > 8:
        return None, "the model's plan has more than 8 steps"

    steps, problems = [], []

    def dependencies(value, index):
        if value is None:
            value = []
        if not isinstance(value, list):
            return None, f"step {index}: depends_on must be a list"
        parsed, seen = [], set()
        for dep in value:
            if isinstance(dep, bool) or not (isinstance(dep, int) or (isinstance(dep, str) and dep.isdigit())):
                return None, f"step {index}: dependency references must be positive step numbers"
            number = int(dep)
            if number < 1 or number >= index:
                return None, f"step {index}: dependency {number} must refer to an earlier step"
            if number in seen:
                return None, f"step {index}: dependency {number} is duplicated"
            seen.add(number)
            parsed.append(number)
        return parsed, ""

    for i, s in enumerate(raw, 1):
        if not isinstance(s, dict):
            problems.append(f"step {i} isn't an object")
            continue
        role = str(s.get("role") or s.get("specialist") or "").strip()
        if registry.get(split_call(role)[0]) is not None:      # measured (qwen2.5:7b): a tool name in the role field
            if not s.get("tool") and not s.get("task"):
                s = dict(s, tool=role)
            role = role_for_tool(split_call(str(s.get("tool") or role))[0]) or role
        try:
            sp = SP.get(role)
        except ValueError:
            problems.append(f"step {i}: '{role}' is not a team role")
            continue
        deps, dep_problem = dependencies(s.get("depends_on", []), i)
        if dep_problem:
            problems.append(dep_problem)
            continue
        task = s.get("task")
        tool_name = s.get("tool")
        if task is not None and tool_name:
            problems.append(f"step {i}: choose either a tool or a delegated task, not both")
            continue
        if task is not None and not tool_name:
            if not isinstance(task, str) or not task.strip():
                problems.append(f"step {i}: delegated task must be non-empty text")
                continue
            steps.append({"kind": "delegate", "task": task.strip()[:1000], "specialist": sp.id, "depends_on": deps})
            continue
        if not isinstance(tool_name, str) or not tool_name.strip():
            problems.append(f"step {i}: provide a tool or a delegated task")
            continue
        args = s.get("args", {})
        tool_name, inline = split_call(tool_name)              # the model copied the signature: app.running*(query='x')
        if inline and not args:
            args = inline
        if isinstance(args, dict):                             # measured: 'path?' copied from the signature's optional mark
            args = {str(k).rstrip("?").strip(): v for k, v in args.items()}
        if not isinstance(args, dict):
            problems.append(f"step {i}: arguments for '{tool_name}' must be an object")
            continue
        tool = registry.get(tool_name)
        if tool is None:
            problems.append(f"step {i}: there is no tool '{tool_name}'")
            continue
        if not sp.allows(tool_name):
            owner = role_for_tool(tool_name)                # the model named the wrong owner: give the step to the role that OWNS
            if owner is None:                               # that tool (its own scope is what runs it) - never a role without it
                problems.append(f"step {i}: '{tool_name}' is outside the {sp.label}'s tools")
                continue
            sp = SP.get(owner)
        params = tool.all_args()
        if len(params) == 1 and len(args) == 1 and next(iter(args)) not in params:
            args = {params[0]: next(iter(args.values()))}      # a one-argument tool: the model's single value under another name
        missing = [key for key in tool.required() if key not in args]
        unknown = [key for key in args if key not in params]
        if missing:
            problems.append(f"step {i}: '{tool_name}' is missing arguments: {', '.join(missing)}")
            continue
        if unknown:
            problems.append(f"step {i}: '{tool_name}' has unknown arguments: {', '.join(unknown)}")
            continue
        steps.append({"tool": tool_name, "args": dict(args), "specialist": sp.id,
                      "depends_on": deps, "expect": str(s.get("expect") or "")[:200]})
    if problems:
        return None, "; ".join(problems[:5])
    return steps, ""


def plan(request: str, intent, registry, router=None, split=None) -> tuple[list[dict] | None, str, str]:
    """(steps, how, problem): how is 'parser', 'model' or 'parser+model'.
    Part by part: what the parser understands becomes a fixed step; only the parts it doesn't go to the model (a smaller,
    easier job - measured to matter for small local models). Parts run in order: each part's first step waits for the
    previous part's last step."""
    steps = parser_plan(request, intent, registry, split)
    if steps:
        return steps, "parser", ""
    if split is None:
        from .fastpath import split as split
    parts = [p for p in split(request) if p.strip()] or [request]
    if len(parts) < 2:
        steps, problem = model_plan(request, router, registry)
        return steps, ("model" if steps else ""), problem
    out: list[dict] = []
    used_model = False
    for part in parts:
        one = parser_plan(part, intent, registry, split=lambda x: [x])
        if not one:
            one, problem = model_plan(part, router, registry)
            if not one:
                return None, "", f"'{part}': {problem}"
            used_model = True
        base = len(out)
        for j, step in enumerate(one):
            step = dict(step)
            deps = [d + base for d in (step.get("depends_on") or [])]
            if base and j == 0 and not deps:
                deps = [base]                                   # this part starts after the previous part's last step
            step["depends_on"] = deps
            out.append(step)
    if len(out) > 8:
        return None, "", "that needs more than 8 steps - split it into smaller requests"
    return out, ("parser+model" if used_model else "parser"), ""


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
            r = registry.get(s["tool"]).risk                 # never CALL a dynamic risk here: for apps.install that is a
            if callable(r):                                  # store lookup over the network just to label a line
                ask = " (may ask you first)"
            else:
                ask = " (asks you first)" if int(r) >= 3 else ""
        out.append(f"{i}. {who}: {s['tool']}({args}){ask}")
    return "\n".join(out)
