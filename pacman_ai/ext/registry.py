"""Tool registry: every ability Pakman has is a Tool. Calls are routed through the Guardian,
logged to the audit trail, timed for the strategy optimizer and fed to the mistake analyzer."""
from __future__ import annotations

import fnmatch
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..security.approvals import ApprovalRequest, Approver, DenyApprover
from ..util import redact, short, truncate
from .companion.policy import REMOTE_SOURCES, adjust as remote_adjust


import contextlib as _contextlib
import contextvars as _contextvars

# "What WOULD happen?" checks (the routing exam, capability listings) set this: risk functions must then decide without
# network or disk lookups. The decision level stays honest (an install still 'asks'); only the preview text is shorter.
PREVIEW_ONLY = _contextvars.ContextVar("pakman_preview_only", default=False)


@_contextlib.contextmanager
def preview_only():
    token = PREVIEW_ONLY.set(True)
    try:
        yield
    finally:
        PREVIEW_ONLY.reset(token)


@dataclass
class Tool:
    name: str
    description: str
    params: dict[str, str]                      # arg name -> description; trailing "?" in the name = optional
    fn: Callable[..., Any]
    risk: Any = 1                               # int, or fn(args) -> (level, reason)
    category: str = "misc"
    untrusted: Any = False                      # bool or fn(args)->bool: output comes from the outside world
    max_output: int = 6000

    def required(self) -> list[str]:
        return [k for k in self.params if not k.endswith("?")]

    def all_args(self) -> list[str]:
        return [k.rstrip("?") for k in self.params]


@dataclass
class ToolResult:
    ok: bool
    output: str
    denied: bool = False
    untrusted: bool = False
    level: int = 0
    data: Any = None


@dataclass
class CallContext:
    approver: Approver = field(default_factory=DenyApprover)
    source: str = "user"
    task_id: int | None = None
    tainted: bool = False
    scope: Any = None                           # core.specialists.Scope: a delegated agent's tool/path/domain/budget limits (narrows only)


CORE_TOOLS = ("fs.read", "fs.list", "browser.search", "browser.fetch", "memory.add",
              "memory.search", "goal.add", "tools.find", "system.info", "app.open")
MEMORY_WRITE_SOURCES = frozenset({"user", "voice", "chat", "desktop", "phone", "bench"})

# Tools a model may only use when YOUR request clearly asks for that kind of thing. From a real log: a misheard "An air drops."
# led a small model to run sfc, net user and winget, and to write a file into the Python folder. These are never offered, and
# never run, unless the request itself mentions what they do.
EXPLICIT_ONLY = {
    # From the user's Windows transcript: a statement like "I don't have Firefox" is
    # context, not a request to launch a browser or other apps.
    "app.open": re.compile(r"\b(?:open|launch|start|run)\b", re.I),
    "app.open_many": re.compile(r"\b(?:open|launch|start)\b", re.I),
    "terminal.run": re.compile(r"\b(?:command|terminal|powershell|cmd|shell|run|exec|echo|ipconfig|ping|netstat|tasklist|install|pip|winget|choco|script|execute|npm|python)\b", re.I),
    "fs.write": re.compile(r"\b(?:write|save|create|make|file|note|document|draft|edit|change|update|fix|add)\b", re.I),
    "fs.append": re.compile(r"\b(?:write|save|add|append|log|note|file)\b", re.I),
    "fs.delete": re.compile(r"\b(?:delete|remove|trash|get rid|clean ?up|erase)\b", re.I),
    "fs.move": re.compile(r"\b(?:move|rename|organi[sz]e|sort|put|tidy)\b", re.I),
    "app.kill": re.compile(r"\b(?:kill|force|end|close|quit|stop)\b", re.I),
    "system.power": re.compile(r"\b(?:shut ?down|power off|restart|reboot|sleep|hibernate|log ?(?:off|out)|sign out)\b", re.I),
    "git.run": re.compile(r"\b(?:git|commit|push|pull|branch|repo)\b", re.I),
    "eyes.codes": re.compile(r"\b(?:bar ?codes?|qr|scan (?:this|the|a) code|product code|upc)\b", re.I),
    "shop.buy": re.compile(r"\b(?:buy|purchase|order|checkout)\b(?!\s+me\s+(?:a\s+)?(?:song|music))", re.I),
}


_LINUX_HINT = re.compile(r"(?:\(|;|:|-)?\s*(?:run:?\s*)?`?sudo (?:apt(?:-get)?|dnf|pacman) install [\w .+-]+`?\)?", re.I)
_CLI_HINT = re.compile(r"\s*[-(]?\s*(?:connect one with |run:?\s*)?`?pacman-ai [a-z-]+(?: [^`)\n]*)?`?\)?", re.I)


def windows_words(text: str) -> str:
    """On Windows, never tell the user to type Linux install commands or command-line tool names they can't use."""
    t = _LINUX_HINT.sub(" (that part isn't available on Windows)", text)
    t = _CLI_HINT.sub("", t)
    t = re.sub(r"\(that part isn't available on Windows\)(?:\s*\(that part isn't available on Windows\))+", "(that part isn't available on Windows)", t)
    return re.sub(r"[ \t]{2,}", " ", t).replace(" .", ".").strip()


def explicitly_asked(tool: str, request: str) -> bool:
    rx = EXPLICIT_ONLY.get(tool)
    return True if rx is None else bool(rx.search(request or ""))


PRIVACY_BLOCKED = ("screen.capture", "screen.read", "screen.observe", "screen.context", "screen.record", "screen.agent", "screen.where",
                   "vision.*", "eyes.get", "eyes.explain", "eyes.lookup", "eyes.codes", "camera.look", "camera.snap", "clipboard.get",
                   "browser.snap", "autonomy.observe", "error.screen", "dev.fix_screen", "lecture.start", "ui.observe", "ocr.*")


def privacy_blocked(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in PRIVACY_BLOCKED)


def privacy_on(cfg) -> bool:
    try:
        return bool(cfg and cfg.get("privacy.mode", False))
    except Exception:  # noqa: BLE001 - unreadable config: privacy mode stays as it was (off)
        return False


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}
        self._lock = threading.RLock()
        self._tl = threading.local()                # the CallContext of the tool running on this thread (for nested calls)
        self.guardian = self.audit = self.bus = self.mistakes = self.strategy = None

    def current_context(self) -> "CallContext | None":
        """The context of the tool call running on this thread, so a tool that runs other tools (a workflow skill) keeps the
        caller's approver, source and taint instead of quietly getting a different one."""
        return getattr(self._tl, "ctx", None)

    def attach(self, guardian, audit, bus, mistakes=None, strategy=None) -> None:
        self.guardian, self.audit, self.bus, self.mistakes, self.strategy = guardian, audit, bus, mistakes, strategy

    # ---- registration
    def register(self, tool: Tool) -> Tool:
        with self._lock:
            self._tools[tool.name] = tool
        return tool

    def add(self, name, description, params=None, risk=1, category=None, untrusted=False):
        """Decorator form: @registry.add("x.y", "does a thing", {"arg": "what"})"""
        def deco(fn):
            self.register(Tool(name, description, params or {}, fn, risk, category or name.split(".")[0], untrusted))
            return fn
        return deco

    def unregister_prefix(self, prefix: str) -> None:
        with self._lock:
            for n in [n for n in self._tools if n.startswith(prefix)]:
                del self._tools[n]

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def all(self) -> list[Tool]:
        return [self._tools[n] for n in self.names()]

    # ---- discovery (keeps prompts small for local models)
    def describe(self, names: list[str] | None = None) -> str:
        lines = []
        for t in self.all():
            if names is not None and t.name not in names:
                continue
            args = ", ".join(f"{k}: {v}" for k, v in t.params.items())
            lines.append(f"- {t.name}({args}) - {t.description}")
        return "\n".join(lines)

    def relevant(self, query: str, k: int = 28, limit: int | None = None, boost: tuple = ()) -> list[str]:
        words = set(re.findall(r"[a-z0-9]{3,}", query.lower()))
        scored = []
        for t in self._tools.values():
            hay = set(re.findall(r"[a-z0-9]{3,}", f"{t.name} {t.description} {t.category}".lower()))
            score = len(words & hay) + (2 if t.category in words else 0) + (1 if boost and t.category in boost else 0)
            scored.append((score, t.name))
        scored.sort(key=lambda x: (-x[0], x[1]))
        picked = [n for s, n in scored if s > 0 and explicitly_asked(n, query)][:k]
        for n in CORE_TOOLS:
            if n in self._tools and n not in picked:
                picked.append(n)
        if limit and len(picked) > limit:
            picked = picked[:limit]
            if "tools.find" in self._tools and "tools.find" not in picked:
                picked[-1] = "tools.find"          # the model can always ask for more tools; keep that door open
        return picked

    def schemas(self, names: list[str]) -> list[dict]:
        """OpenAI/Ollama-style function schemas for native tool calling. '.' in names becomes '__' on the wire."""
        out = []
        for n in names:
            t = self._tools.get(n)
            if not t:
                continue
            props = {k.rstrip("?"): {"type": "string", "description": str(v)[:160]} for k, v in t.params.items()}
            out.append({"type": "function", "function": {
                "name": t.name.replace(".", "__"), "description": t.description[:300],
                "parameters": {"type": "object", "properties": props, "required": t.required()}}})
        return out

    def find(self, query: str, k: int = 12) -> str:
        names = self.relevant(query, k)
        return self.describe(names) or "no matching tools"

    # ---- execution
    def call(self, name: str, args: dict | None, ctx: CallContext | None = None) -> ToolResult:
        ctx = ctx or CallContext()
        args = args if isinstance(args, dict) else {}
        tool = self.get(name)
        if tool is None:
            return ToolResult(False, f"unknown tool '{name}'. Use tools.find to search the catalog.")
        if name == "memory.add" and ctx.source not in MEMORY_WRITE_SOURCES:
            return ToolResult(False, "DENIED: only the user's direct conversation can add personal memories.", denied=True)
        missing = [r for r in tool.required() if r not in args]
        if missing:
            return ToolResult(False, f"missing arguments for {name}: {', '.join(missing)}. Expected: {tool.params}")
        clean = {k: v for k, v in args.items() if k in tool.all_args()}
        summary = short(redact(f"{name} {clean}"), 300)
        if ctx.scope is not None:                      # a specialist/standing agent: its tool set, folders, websites and budget come first
            why = ctx.scope.admit(name, clean)
            if why:
                self.audit.log("tool_out_of_scope", tool=name, args=clean, reason=why, source=ctx.source, task=ctx.task_id)
                return ToolResult(False, f"REFUSED (outside this agent's scope): {why}. Do not try to work around this.", denied=True)
        if ctx.source == "voice_guest":                # a voice that isn't the owner's: only a short allow-list, whatever the tool's risk
            from ..security.voiceprint import GUEST_TOOLS
            if name not in GUEST_TOOLS:
                self.audit.log("tool_denied", tool=name, args=clean, reason="guest voice", source=ctx.source)
                return ToolResult(False, "DENIED: that needs your own voice (guests can only ask for the time, volume, music and stop).", denied=True)

        decision = self.guardian.check(tool, clean, ctx.tainted)
        device = str(getattr(ctx.approver, "remote_device", "") or "")
        dev = {"device": device} if device else {}
        if device or ctx.source in REMOTE_SOURCES:     # your phone: never a shell/admin/secret, and every change is confirmed there
            decision = remote_adjust(name, decision, getattr(self.guardian, "cfg", None) or {})
        if decision.verdict == "deny":
            self.audit.log("tool_denied", tool=name, args=clean, reason=decision.reason, source=ctx.source, **dev)
            self._mistake(name, clean, f"denied: {decision.reason}", ctx)
            return ToolResult(False, f"DENIED by Guardian: {decision.reason}", denied=True, level=decision.level)
        if decision.verdict == "ask":
            req = ApprovalRequest(tool=name, summary=summary, level=decision.level, reason=decision.reason,
                                  source=ctx.source, task_id=ctx.task_id, args=dict(clean))
            if self.bus:
                self.bus.publish("task_waiting", task_id=ctx.task_id, tool=name)
            if not ctx.approver.request(req):
                self.audit.log("tool_declined", tool=name, args=clean, reason=decision.reason, source=ctx.source, **dev)
                custom = getattr(ctx.approver, "decline_message", None)
                msg = custom(req) if callable(custom) else ("The user declined (or did not answer) the approval request. "
                                                            "Do not retry the same action; suggest an alternative or ask the user.")
                return ToolResult(False, msg, denied=True, level=decision.level)
        if self.guardian.estopped:
            return ToolResult(False, "EMERGENCY STOP is active", denied=True, level=decision.level)
        if privacy_blocked(name) and privacy_on(getattr(self.guardian, "cfg", None)):
            # blueprint B: one switch that turns off screen / microphone / camera / clipboard capture, for every caller
            self.audit.log("tool_blocked_privacy", tool=name, source=ctx.source)
            return ToolResult(False, "Privacy mode is on: screen, microphone, camera and clipboard capture are off. "
                                     "Say 'turn off privacy mode' to allow it again.", denied=True, level=decision.level)

        self.audit.log("tool_call", tool=name, args=clean, level=decision.level, source=ctx.source, task=ctx.task_id, **dev)
        if self.bus:
            self.bus.publish("tool_start", tool=name, summary=summary, task_id=ctx.task_id, level=decision.level, desc=tool.description[:80])
        t0 = time.time()
        prev_ctx = getattr(self._tl, "ctx", None)
        self._tl.ctx = ctx
        choice = None
        try:
            out = tool.fn(**clean)
            ok = True
        except Exception as e:  # noqa: BLE001 - tools may fail in any way; report, don't crash the agent
            out, ok = f"{type(e).__name__}: {e}", False
            c = getattr(e, "choice", None)                 # core/actions.needs_choice: the user must pick one option
            if isinstance(c, dict) and c.get("kind") == "choice" and c.get("arg") in tool.all_args() and c.get("options"):
                choice = c
        finally:
            self._tl.ctx = prev_ctx
        dt = time.time() - t0
        if isinstance(out, tuple) and len(out) == 2 and isinstance(out[0], bool):
            ok, out = out
        text = truncate(redact(out if isinstance(out, str) else _fmt(out)), tool.max_output)
        if os.name == "nt":
            text = windows_words(text)
        is_untrusted = bool(tool.untrusted(clean) if callable(tool.untrusted) else tool.untrusted)
        if is_untrusted:
            ctx.tainted = True
            try:                                            # a warning light on outside content (security/injection.py)
                from ..security import injection
                text, kinds = injection.check(text)
                if kinds:
                    self.audit.log("injection_suspected", tool=name, kinds=kinds)
                    if self.bus:
                        self.bus.publish("injection_suspected", tool=name, kinds=kinds, task_id=ctx.task_id)
            except Exception:  # noqa: BLE001 - never lose the tool's result over the check
                pass
        self.audit.log("tool_result", tool=name, ok=ok, secs=round(dt, 2), preview=short(text, 200))
        if self.bus:
            self.bus.publish("tool_end", tool=name, ok=ok, secs=dt, task_id=ctx.task_id)
        if self.strategy:
            self.strategy.record_tool(name, ok, dt)
        if not ok:
            self._mistake(name, clean, text, ctx)
            try:
                from ..core.friendly import hint
                h = hint(text)
                if h and h not in text:
                    text += f"\n(hint: {h})"
            except Exception:  # noqa: BLE001 - a hint is a bonus, never a new failure
                pass
        return ToolResult(ok, text, untrusted=is_untrusted, level=decision.level, data=choice if not ok and choice else None)

    def _mistake(self, name, args, error, ctx):
        if self.mistakes:
            try:
                self.mistakes.record(name, args, error, ctx.source)
            except Exception:
                pass


def _fmt(obj) -> str:
    import json
    try:
        return json.dumps(obj, indent=2, default=str)
    except (TypeError, ValueError):
        return str(obj)
