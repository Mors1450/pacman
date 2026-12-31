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
import os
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
USER_WORDS_TOOLS = ("memory.add", "note.add", "lists.add")

# Follow-on parts a tool ALREADY does, so they are folded into its step instead of becoming a step of their own (or a reason to
# call a model). code.build runs the project's tests in the sandbox, fixes failures and reports "tests PASSED/FAILED" itself
# (dev/codeagent.py), so "...run its test and tell me if it passed" is that one step. Measured: both qwen2.5 models failed this
# request 6/6 (CI run 50748352805) by inventing steps for the testing half.
ABSORBED = {
    "code.build": re.compile(r"^(?:and |then |also )*(?:(?:run|check) (?:its|the|their|my) tests?|test it|make sure it works|"
                             r"tell me (?:if|whether) (?:it|they|the tests?) (?:passed|passes|worked|works|pass)|"
                             r"(?:and )?fix (?:it|any (?:failures|errors|bugs))(?: if (?:it|they) fails?)?)\.?$", re.I),
}
ABSORBED["site.build"] = ABSORBED["code.build"]


def role_for_tool(tool: str) -> str | None:
    order = (("intelligence_analyst",) + ROLE_ORDER) if str(tool).startswith(ANALYST_FIRST) else ROLE_ORDER
    for rid in order:
        try:
            if SP.get(rid).allows(tool):
                return rid
        except ValueError:
            continue
    return None


NOT_CLAUSE = re.compile(r"(?:\s*[,;\u2013\u2014-]\s*(?:but\s+|and\s+)?|\s+(?:but|and)\s+)(?:please\s+)?(?:don'?t|do not|never|without)\b[^.]*\.?$", re.I)


_SECOND_JOB = re.compile(r"\b(?:and (?:then )?|then )(?:save|close|open|type|copy|paste|send|email|print|move|delete|rename)\b", re.I)
_LITERAL_TOOLS = {"app.type", "app.paste", "clipboard.set", "xfer.copy"}   # their text/ends take any words, so a whole-sentence
                                                                            # match can hide a second job


_PRONOUN = re.compile(r"^(?:it|that|this|them|those|these|that one|this one)$", re.I)


def _names_something(it: dict | None) -> bool:
    """A part that is a job of its own: 'open it' (an app called 'it') is not - it leans on the part before it."""
    if not it or not it.get("tool"):
        return False
    vals = [v for v in (it.get("args") or {}).values() if isinstance(v, str) and v.strip()]
    return not (vals and all(_PRONOUN.match(v.strip()) for v in vals))


def _typed_window(step: dict) -> str:
    """The window a step typed or pasted into ('' if it didn't): its bound window title or program."""
    a = step.get("args") or {}
    if step.get("tool") in ("app.type", "app.paste", "app.key"):
        return str(a.get("window") or a.get("app") or "")
    if step.get("tool") == "xfer.copy" and str(a.get("dest", "")).lower().startswith("window:"):
        return str(a["dest"]).split(":", 1)[1].strip()
    return ""


def _compound(request: str, registry) -> list[dict] | None:
    """Whole-sentence requests that are two jobs no single part names: 'open calculator and notepad side by side'."""
    m = re.fullmatch(r"(?:open|launch|start) (?:up )?([\w.+ -]{2,30}?) and ([\w.+ -]{2,30}?) (?:side by side|next to each other|"
                     r"split screen|on (?:each|either) side)\.?", request.strip(), re.I)
    if m and registry.get("app.open_many") is not None and registry.get("window.side_by_side") is not None:
        a, b = m.group(1).strip(), m.group(2).strip()
        return [{"tool": "app.open_many", "args": {"names": f"{a}, {b}"}, "specialist": role_for_tool("app.open_many"),
                 "depends_on": [], "expect": f"{a} and {b} open"},
                {"tool": "window.side_by_side", "args": {"left": a, "right": b}, "specialist": role_for_tool("window.side_by_side"),
                 "depends_on": [1], "expect": f"{a} on the left, {b} on the right"}]
    return None


def parser_plan(request: str, intent, registry, split=None) -> list[dict] | None:
    """Steps from the offline parser, or None when any part needs judgment (then a model plans it, or the chat path does)."""
    # a closing "..., but don't reply to anyone" / "- don't change anything" is a CONSTRAINT, not a step: the parser plans the
    # rest, and the constraint still holds because parser steps never add changes the request didn't ask for
    rest = NOT_CLAUSE.sub("", str(request or "")).strip()
    if rest and rest != str(request).strip():
        request = rest
    if re.fullmatch(r"(?:take|grab|capture) (?:a )?screenshot(?: of (?:my |the )?screen)?,? (?:and|then|and then) (?:copy|put) (?:it|that) "
                    r"(?:to|on|onto|in|into) (?:my |the )?clipboard\.?", str(request).strip(), re.I) and registry.get("screen.capture") is not None:
        return [{"tool": "screen.capture", "args": {"copy": "true"}, "specialist": role_for_tool("screen.capture"), "depends_on": [],
                 "expect": "a screenshot on the clipboard"}]
    both = _compound(request, registry)
    if both:
        return both
    if split is None:
        from .fastpath import split as _split
        split = _split
    parts = [p for p in split(request) if p.strip()] or [request]
    if len(parts) > 8:
        return None
    leans = re.compile(r"\b(?:it|its|it's|them|they|their|that|those|this one)\b", re.I)
    if len(parts) > 1 and any(leans.search(p) for p in parts[1:]):   # '...and tell me how much space IT needs': the later part
        whole = intent(request)                         # leans on the first; the whole sentence may be one request. Only then -
        if whole and (whole.get("tool") in _LITERAL_TOOLS or any(   # 'type hi in notepad and save it as x.txt': an argument
                isinstance(v, str) and _SECOND_JOB.search(v) for v in (whole.get("args") or {}).values())):   # swallowed the
            whole = None                                     # second job - plan the parts instead
        if whole and whole.get("tool") and registry.get(whole["tool"]) is not None and not any(   # otherwise it would DROP a part
                _names_something(intent(p)) for p in parts[1:]) and role_for_tool(whole["tool"]):
            return [{"tool": whole["tool"], "args": dict(whole.get("args") or {}), "specialist": role_for_tool(whole["tool"]),
                     "depends_on": [], "expect": request.strip()[:200]}]
    steps = []
    for part in parts:
        if steps and steps[-1]["tool"] in ABSORBED and ABSORBED[steps[-1]["tool"]].match(part.strip()):
            steps[-1]["expect"] = f"{steps[-1]['expect']}; {part.strip()}"[:200]
            continue
        it = intent(part)
        if (steps and steps[-1]["tool"] == "app.key" and str(steps[-1]["args"].get("combo", "")).lower() == "ctrl+a"
                and re.fullmatch(r"(?:and |then )*copy (?:it|that|them)\.?", part.strip(), re.I)):
            # "select all and copy it": 'it' is the selection, not Pakman's last answer (which plain "copy that" means)
            it = {"tool": "app.key", "args": {"combo": "ctrl+c"}}
        if not it and steps and steps[-1]["tool"] == "app.open":
            # "open notepad and write hello": short literal text (or anything quoted) is typed into the app just opened.
            # "write an essay about X" is composing, not typing - left to the model.
            w = re.fullmatch(r"(?:and |then )*(?:write|type)(?: in| out)? (?:[\"'](.+)[\"']|(?!(?:a|an|the|me|my|some|about)\b)(\S+(?: \S+){0,3}))\.?",
                             part.strip(), re.I)
            if w:
                # bound to that app's window: Pakman focuses it, checks, and stops if another window comes forward
                name = steps[-1]["args"].get("name", "")
                it = {"tool": "app.type", "args": {"text": w.group(1) or w.group(2), "window": name}}
                from ..winapp.closeapp import ALIASES as _progs
                if str(name).strip().lower() in _progs:
                    it["args"].update({"app": str(name).strip().lower(), "open": "false"})
        typed_into = _typed_window(steps[-1]) if steps else ""
        if (not it or it.get("tool") == "clipboard.copy_last") and typed_into \
                and re.fullmatch(r"(?:and |then )*save (?:it|that|the file|this)\.?", part.strip(), re.I):
            # "open notepad, write hi, and save it": Ctrl+S in the window that was just typed into
            it = {"tool": "app.key", "args": {"combo": "ctrl+s", "window": typed_into}}
        sa = re.fullmatch(r"(?:and |then )*save (?:it|that|the file|this)(?: (?:to|on|in|into) (?:my |the )?(desktop|documents|downloads))?"
                          r" as (?:a file called |a file named )?[\"']?([^\\/:*?\"<>|]{1,80}?\.[a-z0-9]{1,6})[\"']?"
                          r"(?: (?:to|on|in|into) (?:my |the )?(desktop|documents|downloads))?\.?", part.strip(), re.I)
        if sa and typed_into:
            # "...and save it as notes.txt": Ctrl+S in THAT window, then the Save As box filled with the full path and the saved
            # file checked on disk (dialog.file never answers a 'replace it?' question)
            folder = (sa.group(1) or sa.group(3) or "desktop").lower()
            path = "~/" + folder.capitalize() + "/" + sa.group(2).strip()
            steps.append({"tool": "app.key", "args": {"combo": "ctrl+s", "window": typed_into}, "specialist": role_for_tool("app.key"),
                          "depends_on": [len(steps)], "expect": "open the Save As box"})
            it = {"tool": "dialog.file", "args": {"path": path, "mode": "save"}}
        if not it or not it.get("tool") or registry.get(it["tool"]) is None:
            return None
        it = dict(it, args=dict(it.get("args") or {}))
        if it["tool"] == "service.go" and steps and steps[-1]["tool"] == "service.go" and steps[-1]["args"].get("service") \
                and not it["args"].get("service"):
            # 'open spotify and play my liked songs': the second step happens in the service the first one opened
            it["args"]["service"] = steps[-1]["args"]["service"]
        if it["tool"] in ("app.key", "app.type", "app.paste") and not it["args"].get("window") and steps:
            # "open notepad and type X", "..., select all, copy this / save it": keys and typing go to the window the previous
            # step worked in - never to whatever happens to be in front
            prev = steps[-1]
            win = (_typed_window(prev) if prev["tool"] in ("app.type", "app.key", "app.paste", "xfer.copy") else
                   prev["args"].get("name") if prev["tool"] == "app.open" else "")
            if win:
                it["args"]["window"] = win
                from ..winapp.closeapp import ALIASES as _progs
                if it["tool"] == "app.type" and prev["tool"] == "app.open" and win.strip().lower() in _progs:
                    # bound by the PROGRAM too (not just a title): two Notepads, or a page titled like it, can't take the text
                    it["args"].update({"app": win.strip().lower(), "open": "false"})
        for k, v in list(it["args"].items()):          # 'install discord and open IT' -> open discord (measured: it opened "it")
            if isinstance(v, str) and v.strip().lower() in ("it", "them", "that", "this", "that one", "this one"):
                prev = steps[-1]["args"] if steps else {}
                obj = next((prev[x] for x in ("name", "title", "query", "service", "path", "topic") if isinstance(prev.get(x), str) and prev.get(x).strip()), "")
                if not obj or re.search(r"\b(?:file|files|folder|thing|stuff)\b", obj, re.I):
                    return None                         # can't tell what 'it' is: leave it to the model / ask
                it["args"][k] = obj
        role = role_for_tool(it["tool"])
        said = role is None and it["tool"] in USER_WORDS_TOOLS
        if said:
            role = "memory_context"
        if role is None:
            return None
        prev = steps[-1] if steps else None
        if (prev and prev["tool"] == "app.open" and it["tool"] == "project.open" and not it["args"].get("app")
                and not prev["args"].get("args")):
            # "open VS Code and open my website project" is ONE action: the project opened IN that app (otherwise VS Code opens
            # twice, the second time without the project). Only a plain app.open with no arguments of its own is folded in.
            prev.update(tool="project.open", args=dict(it["args"], app=prev["args"].get("name", "")), specialist=role,
                        expect=f"{prev['expect']}; {part.strip()}"[:200])
            continue
        steps.append({"tool": it["tool"], "args": dict(it.get("args") or {}), "specialist": role,
                      "depends_on": [len(steps)] if steps else [], "expect": part.strip()[:200], **({"user_words": True} if said else {})})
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


# What words in a request point at which tools. Measured (CI runs 50656196745..50662857704): with ALL ~250 tools in the
# prompt, qwen2.5:7b on a CPU runner needed 120-147 s and the call timed out, and both models picked look-alike tools. The
# Director now shows each role only the tools relevant to the request (plus a few core ones), so prompts are a fraction of
# the size. The validator still accepts ANY tool inside the role's scope - this only decides what the model is shown.
TOPICS = (
    (r"\b(?:remember|note|prefer|preference|forget|recall)\b", ("memory", "note")),
    (r"\b(?:screen|showing|looking at|in front|which app|what app)\b", ("screen", "window")),
    (r"\bwindows?\b|\bapps? (?:are|is) open\b|\bopen (?:apps|programs)\b", ("app.windows", "app.running", "window")),
    (r"\b(?:steam|game|games|install|uninstall|download|how much space|size)\b", ("apps", "game")),
    (r"\b(?:disk|storage|space|clean ?up|cleanup|junk|large files?)\b", ("disk", "storage", "cleanup")),
    (r"\b(?:health|slow|cpu|ram|performance|battery|temperature)\b", ("health", "system.info", "perf", "battery")),
    (r"\b(?:weather|forecast|rain|temperature outside)\b", ("weather",)),
    (r"\b(?:web|search|google|latest|news|release notes?|research|look up|find out|compare|summari[sz]e)\b", ("research", "browser", "web", "news")),
    (r"\b(?:script|code|python|program|test|tests|bug|build|repo|function|compile)\b", ("code", "dev", "sandbox", "project", "test")),
    (r"\b(?:file|files|folder|document|docs?|pdf)\b", ("fs", "doc", "files")),
    (r"\b(?:open|launch|start|run)\b", ("app.open", "service.go")),
    (r"\b(?:play|music|song|spotify|pause|volume)\b", ("media", "service", "audio")),
    (r"\b(?:type|write|click|press|fill)\b", ("app.type", "ui.act", "mouse.click", "app.key")),
    # measured (qwen2.5:3b, CI run 51666812326): "check whether my firewall is on" got app.windows and verify.sources - no
    # security tool was in the brief, so the model picked from what it was shown
    (r"\b(?:firewall|defender|antivirus|virus|malware|uac|security|secure|hacked|ports?|vpn|proxy)\b",
     ("security", "ports", "net.proxy", "file.reputation")),
    (r"\b(?:e-?mails?|inbox|unread|mail)\b", ("mail",)),
)
CORE = {"windows_operator": ("app.open", "app.windows", "screen.observe"), "research_agent": ("research.run", "browser.search"),
        "software_engineer": ("code.run", "fs.read", "fs.write"), "intelligence_analyst": ("health.report", "disk.usage"),
        "memory_context": ("memory.search",), "verification_agent": ("app.windows", "fs.read")}


# Look-alike tools: the planner is shown ONE way to do each thing. Measured (run 50738394511): with both listed, 3B and 7B
# chose game.search (titles only) for "how much space does CS2 need" in 6/6 runs. The aliases still work everywhere else.
SHADOWED = {"game.search": "apps.find", "game.install": "apps.install", "game.uninstall": "apps.uninstall",
            # research.notes = research.run + a saved note; showing both made qwen2.5:7b put research.notes' 'open_sources'
            # on research.run 3/3 runs, twice (runs 50957681167, 50963405352)
            "research.notes": "research.run"}


def relevant(request: str, names: list[str], registry, per_role: int) -> list[str]:
    want = [hint for rx, hints in TOPICS if re.search(rx, request or "", re.I) for hint in hints]
    words = {w for w in re.findall(r"[a-z]{4,}", (request or "").lower())}

    def score(n: str) -> float:
        s = sum(2.0 for h in want if n.startswith(h) or ("." + h) in n or h in n.split(".")[0])
        desc = str(getattr(registry.get(n), "description", "") or "").lower()
        return s + 0.25 * sum(1 for w in words if w in desc)
    ranked = sorted((n for n in names if score(n) > 0), key=lambda n: -score(n))
    return ranked[:per_role]


def roles_brief(registry, per_role: int = 150, request: str | None = None) -> str:
    """Each role, its purpose and tools as exact signatures. With `request`: only the tools relevant to it (plus core ones)."""
    names = registry.names()
    lines = []
    for rid in ROLE_ORDER:
        sp = SP.get(rid)
        allowed = [n for n in names if sp.allows(n) and not n.startswith(("artifact.", "review."))]
        allowed = [n for n in allowed if not (n in SHADOWED and SHADOWED[n] in allowed)]
        if request is not None:
            pick = relevant(request, allowed, registry, min(per_role, 10))
            pick += [c for c in CORE.get(rid, ()) if c in allowed and c not in pick]
            allowed = pick
        lines.append(f"- {rid} ({sp.label}): {PURPOSE[rid]}. Tools: {'; '.join(signature(registry, n) for n in allowed[:per_role])}")
    return "\n".join(lines)


CHANGE_NAME = re.compile(r"(?:^|[._])(?:open|close|kill|end|set|theme|volume|brightness|mute|unmute|play|pause|resume|skip|next|previous|"
                         r"type|key|keys|hotkey|click|scroll|drag|press|install|uninstall|delete|remove|move|rename|write|copy|save|"
                         r"send|create|add|start|stop|run|launch|lock|restart|shutdown|sleep|snap|maximi[sz]e|minimi[sz]e|wifi|"
                         r"bluetooth|power|empty|clean|cleanup|fill|submit|go|act|focus|resize|layout|toggle|enable|disable)(?:$|[._])")


def _changes(registry, name: str, args: dict | None = None) -> bool:
    """Does this tool change something? Shown to the model as '*', and used to refuse unrequested changes.
    Measured: by risk alone, system.theme (risk 1) looked read-only and qwen2.5:7b used it for 'remember I prefer dark mode';
    and dynamic risks were all treated as changes (disk.usage). Now: a changing NAME, or a risk >= 2 for these arguments
    (dynamic risks evaluated in preview-only mode: no lookups)."""
    if name.startswith(("memory.", "note.")):
        return False                                           # saving what the user said is the Memory Agent's own path
    if name.startswith(("research.", "news.", "weather.", "web.")) or name.endswith(("_report", ".report")):
        t = registry.get(name)                                 # reading the web / reports: a change only if its risk says so
        r = getattr(t, "risk", 0)
        return isinstance(r, int) and r >= 2
    if CHANGE_NAME.search(name.split(".", 1)[-1]) or CHANGE_NAME.search(name.split(".", 1)[0] + "."):
        return not name.endswith((".status", ".list", ".find", ".search", ".read", ".info", ".installed", ".progress"))
    t = registry.get(name)
    r = getattr(t, "risk", 0)
    if not callable(r):
        return isinstance(r, int) and r >= 2
    from ..ext.registry import preview_only
    try:
        with preview_only():
            return int(r(dict(args or {}))[0]) >= 2
    except Exception:  # noqa: BLE001 - can't tell: treat as a change (stricter)
        return True


def split_call(text: str) -> tuple[str, dict]:
    """'app.open*(name="notepad")' -> ('app.open', {'name': 'notepad'}). Small models copy the prompt's signature format into the
    tool field (measured on CI). Only the exact key=value literal form is read; anything else stays unparsed and is refused."""
    text = str(text or "").strip()
    m = re.fullmatch(r"([a-z_]+\.[a-z_]+)\*?\s*(?:\((.*)\))?", text, re.S)
    if not m:
        return text, {}
    args: dict = {}
    lit = r"""'[^']*'|"[^"]*"|-?\d+(?:\.\d+)?|true|false"""
    kv = rf"""([a-z_]+)\s*=\s*({lit})"""
    inner = (m.group(2) or "").strip()
    inner = re.sub(r",?\s*\{\s*\}\s*$", "", inner)            # a trailing empty {} (measured: app.open('Notepad', {}))

    def val(v):
        return v[1:-1] if v[:1] in "'\"" else (v.lower() == "true" if v.lower() in ("true", "false") else (float(v) if "." in v else int(v)))
    if inner and re.fullmatch(rf"\s*(?:{lit})(?:\s*,\s*(?:{lit}))*\s*", inner, re.I):
        # plain positional values (measured: qwen2.5:3b writes apps.find('Counter-Strike 2')): mapped to the tool's declared
        # argument order by _validate, which has the registry
        return m.group(1), {"__positional__": [val(v) for v in re.findall(lit, inner, re.I)]}
    if inner and re.fullmatch(r"\s*[a-z_]+\??(?:\s*,\s*[a-z_]+\??)*\s*", inner, re.I):
        # bare names (measured: qwen2.5:3b 'browser.google(query)', 'note.list(count?)'): a copied signature, or unquoted values -
        # _validate decides with the tool's real argument names
        return m.group(1), {"__signature__": [w.strip().rstrip("?") for w in inner.split(",")]}
    if inner and not re.fullmatch(rf"\s*{kv}(?:\s*,\s*{kv})*\s*", inner, re.I):
        return text, {}                                      # calls, chains, lists, expressions: refused as an unknown tool
    for k, v in re.findall(kv, inner, re.I):
        args[k] = val(v)
    return m.group(1), args


CHANGE_WORDS = re.compile(r"\b(?:open|close|quit|install|uninstall|delete|remove|type|write|click|press|play|pause|stop|set|change|switch|"
                          r"turn|move|rename|copy|save|send|create|make|run|start|launch|download|clean|organi[sz]e|kill|end|restart|"
                          r"shut ?down|lock|mute|unmute|volume|scroll|drag|fill|submit|empty|format|reply|post|book|buy|order|schedule|"
                          r"remind|add|edit|fix|update|upgrade|enable|disable|connect|disconnect|maximi[sz]e|minimi[sz]e|snap|resize)\b", re.I)


def asks_for_change(request: str) -> bool:
    """Does the request ask Pakman to CHANGE anything? 'check / find / show / tell / remember / look up' do not. Used to refuse
    plans that would change things nobody asked to change (measured: qwen2.5:7b turned 'remember that I prefer dark mode' into
    system.theme - changing the Windows theme)."""
    text = re.sub(r"\b(?:don'?t|do not|never|without|no need to|not)\s+(?:\w+\s+){0,1}\w+", " ", request or "", flags=re.I)  # "don't install anything"
    return bool(CHANGE_WORDS.search(text))


_WANTS_DIGEST = re.compile(r"(?i)\b(?:summari[sz]e|summary|sum (?:it|them) up|compare|tl;?dr|key points|what (?:it|they) says?)\b")
_SHOW_ONLY = {"browser.google", "browser.pullup", "browser.open", "browser.go", "browser.new_tab", "service.go", "image.pullup"}

_GENERIC = set("that this with from then tell about what which them your user task have make sure please into their there would "
               "could should also some more most like just only each step steps result results then when need want".split())


def _content(text: str) -> set[str]:
    """Meaningful word stems (first 5 letters, so summarise/summarize and window/windows meet)."""
    return {w[:5] for w in re.findall(r"[a-z]{4,}", str(text).lower()) if w not in _GENERIC}


def _near(name: str, names: list[str]) -> str | None:
    """The ONE real tool a misspelt name could mean (edit distance 1, e.g. apps.running -> app.running), else None."""
    def d1(a: str, b: str) -> bool:
        if a == b or abs(len(a) - len(b)) > 1:
            return False
        if len(a) == len(b):
            return sum(x != y for x, y in zip(a, b)) == 1
        s, t = (a, b) if len(a) < len(b) else (b, a)
        return any(t[:i] + t[i + 1:] == s for i in range(len(t)))
    hits = [n for n in names if d1(name, n)]
    return hits[0] if len(hits) == 1 else None


def model_plan(request: str, router, registry) -> tuple[list[dict] | None, str]:
    """(steps, problem). The model chooses roles and tools; nothing it says is trusted until validated."""
    if router is None:
        return None, "no model is available to plan this"
    brief = roles_brief(registry, request=request)
    used: list[str] = []
    # Measured on CI with qwen2.5:3b (run 50534929498): small models pad plans to the maximum and add actions nobody asked for,
    # so the prompt now asks for the fewest steps and marks tools that change things.
    try:
        from .usage import attributed                         # planning is Mission Director work: brain.agent_routes["mission_director"] applies
        with attributed("mission_director|planning"):
            comp = _ask(router, request, brief, registry, used)
            steps, problem = _validate(comp, registry, request)
            if steps is None and getattr(comp, "backend", "") != "offline" and problem:
                # ONE repair round with the validator's exact reason (measured: missing arguments, a step that isn't an object,
                # broken JSON). The second answer is validated exactly like the first; nothing is patched by guessing.
                comp = _ask(router, request, brief, registry, used,
                            feedback=f"Your previous plan was refused: {problem}. Return a corrected plan as JSON only.",
                            previous=str(getattr(comp, "text", "") or "")[:2000])
                steps, problem = _validate(comp, registry, request)
                if steps is None and problem.startswith(UNREQUESTED):
                    # measured (qwen2.5:3b, CI run 51666812326): "read my unread emails ... don't reply" planned app.open twice,
                    # even after the correction. Nobody asked for a change, so the changing steps are DROPPED and the rest
                    # (read-only) is kept - never the other way round.
                    steps, problem = _validate(comp, registry, request, drop_unrequested=True)
                if steps is None:
                    problem = f"{problem} (after one correction)"
    except Exception as e:  # noqa: BLE001
        return None, f"the model couldn't plan it: {type(e).__name__}: {e}"
    return steps, problem


# Readings the instant parser is NOT trusted for as hints: catch-alls that take any leftover words ("run its test" -> terminal.run)
# browser.search too (measured, CI run 51744564687): 'search the web for ... and summarise' reads as the VISIBLE browser search,
# and the hint pulled qwen2.5:3b onto the Windows Operator 3/3 times; web research is the Research Agent's.
WEAK_HINTS = ("terminal.run", "web.search", "browser.google", "browser.search", "research.run", "chat.", "ask.", "app.type", "app.key",
              "ui.act", "ui.click", "mouse.")
_SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|and also|after that|and)\b\s+|\s*[;]\s*|(?<=[a-z])\.\s+", re.I)


def clause_hints(request: str, registry=None) -> list[dict]:
    """The instant parser's reading of each part of a request it could NOT plan whole: [{'clause', 'tool', 'args', 'role'}].
    Pure apart from the parser. Used as hints for the model and to fill arguments it leaves out - always from the user's own
    words, never a guess. Measured (CI run 51678628034): qwen2.5 3b/7b planned memory.search for 'remember that I prefer dark
    mode' and dropped apps.find's name for 'Look up Counter-Strike 2 on Steam'; the parser reads both exactly."""
    from . import offline
    text = NOT_CLAUSE.sub("", request or "").strip()
    out = []
    for clause in _SPLIT.split(text):
        clause = clause.strip(" ,.")
        if len(clause) < 4:
            continue
        try:
            r = offline.intent(clause)
        except Exception:  # noqa: BLE001 - a parser hiccup must not stop planning
            r = None
        tool = (r or {}).get("tool")
        if not tool or tool.startswith(WEAK_HINTS) or (registry is not None and registry.get(tool) is None):
            continue
        args = dict((r or {}).get("args") or {})
        if any(isinstance(v, str) and re.match(r"^(?:it|them|that|this|those|these)\b", v.strip(), re.I) for v in args.values()):
            continue                                           # 'open it in Notepad' -> app 'it in Notepad': not a reading to pass on
        if tool in USER_WORDS_TOOLS:
            # a model-written plan can never save memory (only the user's own words through the parser can), so the hint is the
            # Memory agent's task, which proposes the memory for the user to confirm
            out.append({"clause": clause, "tool": "", "args": {}, "role": "memory_context", "task": clause})
            continue
        role = role_for_tool(tool)
        if role:
            out.append({"clause": clause, "tool": tool, "args": args, "role": role})
    return out[:6]


def _hint_text(hints: list[dict]) -> str:
    if not hints:
        return ""
    # as ready-made steps: qwen2.5:7b (CI run 51744564687) ignored "memory_context: task ..." written as prose and planned
    # memory.search for 'remember that I prefer dark mode' 3/3 times
    def step(h):
        return {"role": h["role"], "task": h["task"]} if h.get("task") else {"role": h["role"], "tool": h["tool"], "args": h["args"]}
    lines = [f"- '{h['clause']}' -> {json.dumps(step(h), ensure_ascii=False)}" for h in hints]
    return ("Pakman's phrase parser read these parts of the request as these steps (use them where they fit; they may not cover "
            "everything, and a 'task' step is how something is handed to that role):\n" + "\n".join(lines) + "\n\n")


def _ask(router, request, brief, registry, used, feedback: str = "", previous: str = ""):
    extra = ([{"role": "assistant", "content": previous}, {"role": "user", "content": feedback}] if feedback else [])
    hints = _hint_text(clause_hints(request, registry))
    return router.complete(
        [{"role": "user", "content": f"Request: {request}\n\n{hints}Team roles and the ONLY tools each may use, with their EXACT argument "
                                     f"names (? = optional):\n{brief}\n\n"
                                     "Write the FEWEST steps that do exactly what was asked - most requests need 1 to 3, never more than 8. "
                                     "Put the tool name alone in \"tool\" and its arguments by name in \"args\". 'Remember' or 'note' "
                                     "something is the memory_context role's job - never change a setting to satisfy it. "
                                     "Do NOT add anything the user didn't ask for: tools marked * change things (open, click, type, install, "
                                     "delete...) and may only be used when the request asks for that change; a request to check, find, show "
                                     "or tell uses only unmarked tools. Give each step to the role whose job it is and use only that role's "
                                     "tools. JSON only: {\"steps\":[{\"role\":\"windows_operator\",\"tool\":\"x.y\","
                                     "\"args\":{},\"depends_on\":[],\"expect\":\"what will be true after\"}]}. depends_on lists earlier step "
                                     "numbers (1-based) a step needs. A step may instead be {\"role\":\"research_agent\",\"task\":\"...\"} to "
                                     "hand that role a sub-task it plans itself."}] + extra,
        "You are the Mission Director of a desktop assistant. You split requests into steps and give each to one specialist. "
        "Reply with JSON only.", hint="normal", json_mode=True, max_tokens=1200)


UNREQUESTED = "the request doesn't ask to change anything"
PADDING = ("app.open", "app.focus", "service.go", "browser.open", "browser.go", "window.focus", "window.maximize", "window.restore")


def _validate(comp, registry, request: str = "", drop_unrequested: bool = False) -> tuple[list[dict] | None, str]:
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
    raw_of: list[int] = []                                     # raw step number of each accepted step
    folded: dict[int, int] = {}                                # raw step absorbed -> the raw step that already does it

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
        if (not s.get("tool") and isinstance(s.get("task"), str) and " " not in s["task"].strip()
                and registry.get(split_call(s["task"].strip())[0]) is not None):
            # measured (qwen2.5:3b, CI run 50875043769): a tool name in the task field ("note.create", "browser.google").
            # Read it as that tool; it then passes the same scope and argument checks as any tool step.
            s = {k: v for k, v in s.items() if k != "task"} | {"tool": s["task"].strip()}
        if not role and isinstance(s.get("tool"), str):         # measured (qwen2.5:3b): a real tool with no role. Every tool has
            role = role_for_tool(split_call(s["tool"])[0]) or ""   # exactly one owner, so code fills it in - no model guess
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
            if request and not (_content(task) & _content(request)):
                # measured (qwen2.5:3b, CI run 50761081790): "open Spotify and tell me which windows are open" grew 5 invented
                # delegations. Work that shares no word with the request wasn't asked for.
                problems.append(f"step {i}: the delegated task '{task.strip()[:80]}' isn't part of what was asked")
                continue
            steps.append({"kind": "delegate", "task": task.strip()[:1000], "specialist": sp.id, "depends_on": deps})
            raw_of.append(i)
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
        if tool is None and "." in tool_name and tool_name.split(".", 1)[0] in SP.SPECIALISTS:
            # a ROLE name as the prefix (qwen2.5:3b: 'memory_context.search'): the one tool in that role's scope with that ending
            r_sp = SP.SPECIALISTS[tool_name.split(".", 1)[0]]
            ends = [n for n in registry.names() if n.endswith("." + tool_name.split(".", 1)[1]) and r_sp.allows(n)]
            if len(ends) == 1:
                tool_name, tool = ends[0], registry.get(ends[0])
        if tool is None:
            near = _near(tool_name, registry.names()) if re.fullmatch(r"[a-z_]+\.[a-z_]+", tool_name) else None
            if near is None:
                # the repair round is told which REAL tools share the prefix (measured, qwen2.5:3b CI run 53029948358: invented
                # 'fs.new' twice when only told it didn't exist). Informing, not guessing: the model still has to choose.
                fam = sorted(n for n in registry.names() if n.split(".", 1)[0] == tool_name.split(".", 1)[0])[:24]
                problems.append(f"step {i}: there is no tool '{tool_name}'"
                                + (f" (the real {tool_name.split('.', 1)[0]}.* tools: {', '.join(fam)})" if fam and "." in tool_name else ""))
                continue
            tool_name, tool = near, registry.get(near)          # measured: apps.running -> app.running (one real tool that close)
        sig = args.pop("__signature__", None) if isinstance(args, dict) else None
        if sig is not None:
            # all of them are the tool's own argument names: a copied signature with no values (dropped - a missing required
            # argument is then reported with the allowed names). Otherwise they were unquoted values: read them in order.
            args = {} if all(w.lower() in tool.all_args() for w in sig) else {"__positional__": sig}
        positional = args.pop("__positional__", None) if isinstance(args, dict) else None
        if positional is not None:
            names_ = tool.all_args()
            if len(positional) > len(names_):
                problems.append(f"step {i}: '{tool_name}' takes {len(names_)} argument(s), the plan gave {len(positional)}")
                continue
            args = dict(zip(names_, positional))               # in the tool's declared order, as its signature shows
        if not sp.allows(tool_name):
            owner = role_for_tool(tool_name)                # the model named the wrong owner: give the step to the role that OWNS
            if owner is None:                               # that tool (its own scope is what runs it) - never a role without it
                problems.append(f"step {i}: '{tool_name}' is outside the {sp.label}'s tools")
                continue
            sp = SP.get(owner)
        if tool_name.startswith(ANALYST_FIRST) and sp.id != "intelligence_analyst" and SP.get("intelligence_analyst").allows(tool_name):
            # policy, not a guess: health and diagnostics belong to the read-only Analyst first (ANALYST_FIRST). Measured
            # (qwen2.5:3b, CI run 51551572620): "check my PC health" planned on the Windows Operator, which can also read it.
            sp = SP.get("intelligence_analyst")
        params = tool.all_args()
        if len(params) == 1 and len(args) == 1 and next(iter(args)) not in params and (
                params[0] in tool.required() or not _changes(registry, tool_name, {})):
            # a one-argument tool: the model's single value under another name. Not for an OPTIONAL argument of a tool that
            # changes things: 'system.lock(now=true)' must not become 'lock in true minutes' - it's refused as unknown instead
            args = {params[0]: next(iter(args.values()))}
        missing = [key for key in tool.required() if key not in args]
        unknown = [key for key in args if key not in params]
        if unknown and not params and not _changes(registry, tool_name, {}):
            # a read-only tool that takes NO arguments (qwen2.5:3b: media.now(name=...)): extra values can't change what it does
            args, unknown = {}, []
        # The repair round needs the ALLOWED names: qwen2.5:7b (run 50957681167) repeated research.notes' 'open_sources' on
        # research.run three times when told only that it was unknown.
        accepts = f" ({tool_name} accepts only: {', '.join(params) or 'no arguments'})"
        builds = [raw_of[k] for k, st in enumerate(steps) if st.get("tool") in ABSORBED]
        if missing == ["path"] and tool_name in ("dev.test", "project.test") and builds:
            # measured (qwen2.5:3b, CI run 51536182516): "write a script, run its test" planned code.build THEN dev.test with no
            # folder. code.build already runs the tests it wrote and reports them (dev/codeagent.py), so that step is the build's.
            folded[i] = builds[-1]
            continue
        if missing:
            # the user said it; the model left it out (qwen2.5:3b, run 51678628034: apps.find with no name, after the correction
            # too). Fill ONLY missing values, ONLY from the parser's reading of a part of the request that names the same tool.
            for h in clause_hints(request, registry):
                if h["tool"] == tool_name and all(k in h["args"] for k in missing):
                    args = dict(args, **{k: h["args"][k] for k in missing})
                    missing = []
                    break
        if missing:
            problems.append(f"step {i}: '{tool_name}' is missing arguments: {', '.join(missing)}{accepts}")
            continue
        if unknown:
            problems.append(f"step {i}: '{tool_name}' has unknown arguments: {', '.join(unknown)}{accepts}")
            continue
        same = next((raw_of[k] for k, st in enumerate(steps) if st.get("tool") == tool_name and st.get("args") == dict(args)), None)
        if same is not None and not _changes(registry, tool_name, args):
            # measured (qwen2.5:3b, CI run 51586642856): storage.drives twice, storage.duplicates twice. The same read-only call
            # gives the same answer: the copy is that first step (a changing call is never folded - it may be meant twice)
            folded[i] = same
            continue
        steps.append({"tool": tool_name, "args": dict(args), "specialist": sp.id,
                      "depends_on": deps, "expect": str(s.get("expect") or "")[:200]})
        raw_of.append(i)
    if folded and not problems:
        pos = {raw: k + 1 for k, raw in enumerate(raw_of)}
        pos.update({raw: pos[into] for raw, into in folded.items()})
        for k, st in enumerate(steps, 1):                       # step numbers shift once a step is folded away
            st["depends_on"] = sorted({pos[d] for d in st.get("depends_on") or [] if pos[d] != k})
    if not problems and request and _WANTS_DIGEST.search(request):
        # measured (qwen2.5 3B AND 7B, CI run 50944547259): "search the web for X and summarise them" planned as browser.google,
        # which only OPENS a page in the user's browser - Pakman gets no text back, so there is nothing to summarise.
        readers = [s for s in steps if s.get("kind") == "delegate" or s.get("tool") not in _SHOW_ONLY]
        if steps and not readers:
            problems.append(f"{', '.join(sorted({s['tool'] for s in steps}))} only shows a page in the browser and returns no text to "
                            "summarise - use research.run (or browser.search) so the result can be read and summarised")
    if not problems and request and not asks_for_change(request):
        changing = [s["tool"] for s in steps if s.get("tool") and _changes(registry, s["tool"], s.get("args"))]
        if changing and drop_unrequested and all(t.startswith(PADDING) for t in changing):
            # only navigation padding (opening / focusing an app or page) is dropped; a step that changes something else may be
            # the model's wrong tool for a real part of the request (system.theme for 'remember dark mode'), so it still refuses
            keep = [k for k, s in enumerate(steps, 1) if not (s.get("tool") and _changes(registry, s["tool"], s.get("args")))]
            new_no = {old: new for new, old in enumerate(keep, 1)}
            steps = [dict(steps[old - 1], depends_on=sorted(new_no[d] for d in steps[old - 1].get("depends_on") or [] if d in new_no))
                     for old in keep]
            if not steps:
                problems.append(f"{UNREQUESTED}, and every step of the plan would ({', '.join(changing[:3])})")
        elif changing:                                         # nobody asked for a change: never ship one (blueprint 189)
            problems.append(f"{UNREQUESTED}, but the plan would use {', '.join(changing[:3])}")
    if problems:
        return None, "; ".join(problems[:5])
    return _bind_ui(_bind_folder(steps, request)), ""


_WIN_FOLDER = re.compile(r"(?<![\w])[A-Za-z]:\\[^\s\"'<>|?*]*")
_WRITES_FILE = ("fs.write", "fs.append", "doc.create", "sheet.create")


def _is_dir(p: str) -> bool:
    try:
        return os.path.isdir(p)
    except (OSError, ValueError):
        return False


def _bind_folder(steps: list[dict], request: str) -> list[dict]:
    """"Create notes.txt inside D:\\Work": a model often writes the path as the bare name, which would land in the default
    folder instead (measured, qwen2.5:7b CI run 52945030892: fs.write path='pakman-note-9680.txt'). When YOUR words name
    exactly one existing folder and the file's bare name, the step is pointed at that folder. Only from the request; a path
    the model wrote with a folder is never changed."""
    folders = {f.rstrip(".,;:)!") for f in _WIN_FOLDER.findall(request or "")}
    folders = {f for f in folders if f and _is_dir(f)}
    if len(folders) != 1:
        return steps
    folder = folders.pop()
    low = (request or "").lower()
    for st in steps:
        a = st.get("args") or {}
        name = str(a.get("path") or "").strip().strip('"')
        if st.get("tool") not in _WRITES_FILE or not name or "/" in name or "\\" in name or ":" in name or name.startswith("~"):
            continue
        if name.lower() in low:
            a["path"] = folder.rstrip("\\") + "\\" + name
    return steps


_UI_CHAIN = ("app.open", "app.type", "app.key", "app.paste", "xfer.copy", "window.arrange", "ui.click", "ui.act", "ui.invoke",
             "mouse.click", "mouse.double_click", "mouse.drag", "mouse.scroll", "dialog.file", "dialog.answer", "app.close_all")


def _bind_ui(steps: list[dict]) -> list[dict]:
    """A model's desktop steps happen one after another on ONE screen: each waits for the desktop step before it (measured,
    qwen2.5:3b CI run 52540924132: 'open Notepad, type X, open Explorer' ran Explorer beside the typing, so the text had nowhere
    safe to go). Typing/keys with no window go to the app the plan opened just before - never to whatever is in front."""
    from ..winapp.closeapp import ALIASES as progs
    last_ui = 0
    opened = ""
    for k, st in enumerate(steps, 1):
        tool = st.get("tool") or ""
        if tool not in _UI_CHAIN:
            continue
        a = st.setdefault("args", {})
        if tool in ("app.type", "app.key", "app.paste") and not a.get("window") and not a.get("app") and opened:
            a["window"] = opened
            if tool == "app.type" and opened.strip().lower() in progs:
                a.update(app=opened.strip().lower(), open="false")
        if last_ui and last_ui not in (st.get("depends_on") or []):
            st["depends_on"] = sorted(set(st.get("depends_on") or []) | {last_ui})
        if tool == "app.open":
            opened = str(a.get("name") or "")
        last_ui = k
    return steps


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
