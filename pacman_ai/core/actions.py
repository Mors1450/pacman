"""Typed action contracts for the operator runtime (CLAUDE.md "Advanced Windows Operator architecture").

Actions are data, not free-form command strings:

  ActionSpec          one step: tool + exact args (or a delegated specialist sub-task), idempotency, timeout, retries,
                      dependencies and how its postcondition is verified
  RiskDecision        what the Guardian said about it (allow / ask / deny + level + reason)
  ApprovalGrant       a user approval bound to the exact tool + args fingerprint, scoped to one mission step, with expiry
  ExecutionResult     what happened when it ran (ok, output, error category, attempts, timing)
  VerificationResult  an independent check of the postcondition: passed / failed / unverified (no check != a pass)
  MissionState        drafted -> queued -> awaiting_approval -> running -> verifying -> completed / partial / blocked /
                      cancelled / failed (plus paused after a restart or a user pause)

Nothing here touches Windows or the network; the runtime (core/missionrt.py) executes these through the normal
tool registry, so the Guardian, approvals, Emergency Stop and the audit log apply to every step."""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

# ---------------------------------------------------------------- states


class MissionState:
    DRAFTED = "drafted"
    QUEUED = "queued"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    VERIFYING = "verifying"
    PAUSED = "paused"
    COMPLETED = "completed"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    FAILED = "failed"

    ALL = (DRAFTED, QUEUED, AWAITING_APPROVAL, RUNNING, VERIFYING, PAUSED, COMPLETED, PARTIAL, BLOCKED, CANCELLED, FAILED)
    TERMINAL = frozenset({COMPLETED, PARTIAL, CANCELLED, FAILED})
    ACTIVE = frozenset({QUEUED, RUNNING, VERIFYING})          # a worker owns it (or will soon)


# Which state changes are legal. Anything else is a bug and raises, so a mission can never jump from
# "cancelled" back to "running" by accident (e.g. a late worker thread finishing after an Emergency Stop).
_MOVES = {
    MissionState.DRAFTED: {MissionState.QUEUED, MissionState.CANCELLED},
    MissionState.QUEUED: {MissionState.RUNNING, MissionState.CANCELLED, MissionState.PAUSED},
    MissionState.RUNNING: {MissionState.VERIFYING, MissionState.AWAITING_APPROVAL, MissionState.COMPLETED, MissionState.PARTIAL,
                           MissionState.BLOCKED, MissionState.CANCELLED, MissionState.FAILED, MissionState.PAUSED, MissionState.RUNNING},
    MissionState.VERIFYING: {MissionState.RUNNING, MissionState.COMPLETED, MissionState.PARTIAL, MissionState.BLOCKED,
                             MissionState.CANCELLED, MissionState.FAILED, MissionState.PAUSED},
    MissionState.AWAITING_APPROVAL: {MissionState.QUEUED, MissionState.CANCELLED, MissionState.PARTIAL, MissionState.FAILED, MissionState.BLOCKED},
    MissionState.PAUSED: {MissionState.QUEUED, MissionState.CANCELLED},
    MissionState.BLOCKED: {MissionState.QUEUED, MissionState.CANCELLED, MissionState.FAILED, MissionState.PARTIAL},
    MissionState.COMPLETED: set(),
    MissionState.PARTIAL: set(),
    MissionState.CANCELLED: set(),
    MissionState.FAILED: set(),
}


def can_move(cur: str, new: str) -> bool:
    return new in _MOVES.get(cur, set())


class StepState:
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    VERIFYING = "verifying"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    UNCERTAIN = "uncertain"     # a non-idempotent step was interrupted mid-flight: it may or may not have happened. Never re-run automatically.
    NEEDS_ANSWER = "needs_answer"   # the tool can't go on without the user choosing one option (which project? did you mean...?)
    WAITING_SERVICE = "waiting_service"   # the network/AI provider was unreachable BEFORE anything happened: tried again later by itself

    FINISHED = frozenset({DONE, FAILED, SKIPPED, CANCELLED})


# ---------------------------------------------------------------- helpers


def canonical_args(args: dict | None) -> str:
    return json.dumps(args if isinstance(args, dict) else {}, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


def fingerprint(tool: str, args: dict | None) -> str:
    """Stable identity of an exact action. Changing the tool or ANY argument changes the fingerprint (and so needs a new approval)."""
    return hashlib.sha256(f"{tool}\n{canonical_args(args)}".encode("utf-8")).hexdigest()


_TRANSIENT = re.compile(r"(?i)\b(?:timed? ?out|timeout|temporar(?:y|ily)|try again|connection (?:reset|refused|aborted)|"
                        r"unreachable|rate.?limit|too many requests|\b429\b|\b502\b|\b503\b|\b504\b|busy|unavailable|"
                        r"WinError 10054|WinError 10060|WinError 32)\b")


def needs_choice(exc_type, question: str, arg: str, options, labels=None) -> Exception:
    """An exception that says 'I need the user to pick ONE of these', for the mission runtime to ask instead of failing.
    `arg` is the tool argument the answer replaces; `options` are the exact values it may take (labels are what the user sees).
    Any exception type works (FileNotFoundError stays catchable as before): the choice rides on a `choice` attribute."""
    options = [str(o) for o in options][:10]
    labels = [str(x) for x in (labels or options)][:10]
    e = exc_type(question + "\n" + "\n".join(f"  {i}. {lab}" for i, lab in enumerate(labels, 1)))
    e.choice = {"kind": "choice", "question": str(question)[:300], "arg": str(arg), "options": options, "labels": labels}
    return e


# The request never reached (or was turned away by) the service, so nothing happened and running the step again later is safe
# even for a non-idempotent step. Timeouts and 502/504 are NOT here: the service may have acted before the answer was lost.
_UNREACHED = re.compile(r"(?i)(?:connection refused|actively refused|WinError 1006[15]|WinError 10051|getaddrinfo failed|"
                        r"name resolution|name or service not known|network is unreachable|no route to host|"
                        r"\b503\b|service unavailable|\b429\b|too many requests|rate.?limit(?:ed)?|"
                        r"isn't responding\. Check that (?:provider|your selected)|local AI model isn't responding|"
                        r"cloud AI providers aren't responding)")


def unreached(output: str) -> bool:
    """True when the error shows the request never got through (see _UNREACHED). Pure."""
    return bool(_UNREACHED.search(str(output or "")))


def classify_error(output: str, denied: bool = False) -> str:
    """'denied' | 'transient' | 'error'. Only transient errors are ever retried (and only for idempotent steps)."""
    if denied:
        return "denied"
    return "transient" if _TRANSIENT.search(output or "") else "error"


# ---------------------------------------------------------------- UI actions: what is safe to repeat (blueprint 113)
# Desktop input is NEVER assumed idempotent: a second click/keypress/invoke can add, toggle back, submit twice or type twice.
UI_INPUT_TOOLS = {"mouse.click", "mouse.drag", "mouse.scroll", "mouse.double_click", "ui.click", "ui.invoke", "app.type", "app.key",
                  "keyboard.type", "keyboard.key", "keyboard.hotkey", "keyboard.press", "dialog.file"}
UI_READ_TOOLS = {"screen.observe", "screen.where", "screen.context", "ui.elements", "app.windows", "app.running", "screen.read"}
_SAME_TWICE_ACTIONS = {"set_value", "focus", "select"}   # setting a field to X, focusing or selecting an item twice ends the same way
# The control/window was not there yet: these are raised while RESOLVING the target, before any input reaches Windows.
# Anchored at the START of the error (the registry writes "<ExceptionType>: <message>"), so text from a window - a control
# named "NOT_FOUND: x" quoted inside a NOT VERIFIED message after a real press - can never make a click look "not started".
_NOT_STARTED = re.compile(r"^(?:RuntimeError: |Problem: |UiaError: )?(?:(?:NOT_FOUND|NO_WINDOW|NOT_VISIBLE|DISABLED): |"
                          r"no open window titled like |there is no window in front)")


def ui_idempotent(tool: str, args: dict | None) -> bool | None:
    """True / False when Pakman KNOWS whether repeating this desktop action is harmless; None = no opinion (the plan decides,
    default no). A plan that claims a click or invoke is idempotent is overruled."""
    tool = str(tool or "")
    if tool in UI_READ_TOOLS:
        return True
    if tool in UI_INPUT_TOOLS:
        return False
    if tool == "ui.act":
        return str((args or {}).get("action", "")).strip().lower() in _SAME_TWICE_ACTIONS
    return None


def not_started(tool: str, output: str) -> bool:
    """A desktop action that failed before acting - its window or control was not there (yet). Nothing happened, so waiting and
    trying again is safe even for a click. Only for tools whose target is resolved before any input is sent."""
    return (tool in ("ui.act", "screen.where", "app.type", "app.key", "ui.invoke") or tool in UI_READ_TOOLS) and bool(_NOT_STARTED.search(output or ""))


# ---------------------------------------------------------------- retry policy (shared by core/missions.py and core/missionrt.py)


@dataclass(frozen=True)
class RetryPolicy:
    """One explicit rule for every automatic retry in Pakman's mission layers.

    * only IDEMPOTENT work is retried automatically (a non-idempotent step/part is never auto-repeated)
    * only transient failures (timeouts, rate limits, connection resets...) count; a refusal, denial or a real error does not
    * attempts are bounded (`max_attempts` counts the first run); backoff doubles from `base_s` up to `cap_s`
    * an explicit retry the user asks for is still bounded by `hard_cap` attempts in total"""
    max_attempts: int = 1
    base_s: float = 1.0
    cap_s: float = 30.0
    hard_cap: int = 5

    def __post_init__(self):
        object.__setattr__(self, "max_attempts", max(1, min(int(self.max_attempts), int(self.hard_cap))))

    def should_retry(self, attempts_so_far: int, error_kind: str, idempotent: bool) -> bool:
        return bool(idempotent) and error_kind in ("transient", "timeout") and int(attempts_so_far) < self.max_attempts

    def delay(self, attempts_so_far: int) -> float:
        return min(self.cap_s, self.base_s * (2 ** max(0, int(attempts_so_far) - 1)))

    def may_retry_explicitly(self, attempts_so_far: int) -> bool:
        return int(attempts_so_far) < self.hard_cap


# ---------------------------------------------------------------- contracts


@dataclass(frozen=True)
class VerifySpec:
    """How to check a step's postcondition from an INDEPENDENT observation.

    kind: tool          run a read-only tool (risk 0 only) and require `expect` (regex) in its output
          file_exists   `path` exists                    file_absent  `path` does not exist
          file_contains `path` exists and contains `text`
          builtin       use Pakman's per-tool checks (core/verifyact.py) for this step's tool
          agent         an independent Verification Agent sub-task (read-only) checks the step's result and published
                        artifacts and must return a verdict with evidence (delegated steps only)
    """
    kind: str = "builtin"
    tool: str = ""
    args: dict = field(default_factory=dict)
    expect: str = ""
    path: str = ""
    text: str = ""
    wait: float = 5.0                    # tool / file checks: keep re-checking (read-only) for up to this many seconds, because
                                         # a desktop result (a window, a saved file) often appears a moment after the action

    KINDS = ("tool", "file_exists", "file_absent", "file_contains", "builtin", "agent", "ui")
    # ui: args = {window, automation_id|name|role, prop: name|value|toggle|enabled, match: equals|contains}; text = expected value

    @classmethod
    def from_dict(cls, d: dict | None) -> "VerifySpec | None":
        if not d:
            return None
        if not isinstance(d, dict):
            raise ValueError("verify must be an object")
        kind = str(d.get("kind") or "builtin")
        if kind not in cls.KINDS:
            raise ValueError(f"verify.kind must be one of {cls.KINDS}")
        args = d.get("args") or {}
        if not isinstance(args, dict):
            raise ValueError("verify.args must be an object")
        expect = str(d.get("expect") or "")
        if expect:
            try:
                re.compile(expect)                               # fail at creation, not mid-mission
            except re.error as e:
                raise ValueError(f"verify.expect is not a valid pattern: {e}") from None
        try:
            wait = max(0.0, min(float(d.get("wait", 5.0)), 30.0))
        except (TypeError, ValueError):
            raise ValueError("verify.wait must be a number of seconds") from None
        if kind == "ui":
            if not (args.get("automation_id") or args.get("name") or args.get("role")):
                raise ValueError("verify.kind ui needs args.automation_id, args.name or args.role")
            if str(args.get("prop") or "value") not in ("name", "value", "toggle", "enabled"):
                raise ValueError("verify.args.prop must be name, value, toggle or enabled")
            if str(args.get("match") or "equals") not in ("equals", "contains"):
                raise ValueError("verify.args.match must be equals or contains")
        return cls(kind, str(d.get("tool") or ""), dict(args), expect, str(d.get("path") or ""), str(d.get("text") or ""), wait)


@dataclass
class ActionSpec:
    """One typed step. kind='tool' runs exactly `tool(**args)`; kind='delegate' hands `task` to a specialist agent
    together with the mission's objective and constraints."""
    tool: str = ""
    args: dict = field(default_factory=dict)
    kind: str = "tool"
    task: str = ""                       # delegate: the sub-task text
    specialist: str = ""                 # delegate: which specialist (core/specialists.py)
    idempotent: bool = False             # safe to run twice with the same effect? Default NO: never assume it.
    timeout_s: float = 120.0
    max_retries: int = 0                 # forced to 0 for non-idempotent steps
    depends_on: list = field(default_factory=list)   # indexes (1-based) of earlier steps
    verify: VerifySpec | None = None
    expect: str = ""                     # plain-language postcondition shown to the user
    target: str = ""                     # plain-language target identity (window, file, device...)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def __post_init__(self):
        if self.kind == "tool" and ui_idempotent(self.tool, self.args) is False:
            self.idempotent = False                                # a plan can't make a click/keypress "safe to repeat"
        if not self.idempotent:
            self.max_retries = 0
        self.max_retries = max(0, min(int(self.max_retries), 5))
        self.timeout_s = max(1.0, min(float(self.timeout_s), 3600.0))

    @property
    def fingerprint(self) -> str:
        if self.kind == "delegate":
            return fingerprint(f"delegate:{self.specialist}", {"task": self.task})
        return fingerprint(self.tool, self.args)

    def label(self) -> str:
        if self.kind == "delegate":
            return f"[{self.specialist or 'specialist'}] {self.task}"
        return f"{self.tool} {canonical_args(self.args)}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["verify"] = asdict(self.verify) if self.verify else None
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "ActionSpec":
        if isinstance(d, ActionSpec):
            return d
        if not isinstance(d, dict):
            raise ValueError("a step must be an object")
        kind = str(d.get("kind") or ("delegate" if d.get("task") and not d.get("tool") else "tool"))
        if kind not in ("tool", "delegate"):
            raise ValueError("step kind must be 'tool' or 'delegate'")
        args = d.get("args") or {}
        if not isinstance(args, dict):
            raise ValueError("step args must be an object")
        deps = d.get("depends_on") or []
        if not isinstance(deps, list) or not all(isinstance(x, int) or str(x).isdigit() for x in deps):
            raise ValueError("depends_on must be a list of step numbers")
        spec = cls(tool=str(d.get("tool") or ""), args=dict(args), kind=kind, task=str(d.get("task") or ""),
                   specialist=str(d.get("specialist") or ""), idempotent=bool(d.get("idempotent", False)),
                   timeout_s=float(d.get("timeout_s", 120.0)), max_retries=int(d.get("max_retries", 0)),
                   depends_on=[int(x) for x in deps], verify=VerifySpec.from_dict(d.get("verify")),
                   expect=str(d.get("expect") or ""), target=str(d.get("target") or ""))
        if d.get("id"):
            spec.id = str(d["id"])[:40]
        return spec

    def validate(self, registry, index: int) -> list[str]:
        """Schema check against the real tool registry. Returns problems (empty = valid)."""
        probs = []
        if any(dep >= index or dep < 1 for dep in self.depends_on):
            probs.append(f"step {index}: depends_on may only name earlier steps")
        if self.kind == "delegate":
            if not self.task.strip():
                probs.append(f"step {index}: a delegated step needs a task")
            return probs
        tool = registry.get(self.tool) if registry is not None else None
        if tool is None:
            return probs + [f"step {index}: unknown tool '{self.tool}'"]
        missing = [k for k in tool.required() if k not in self.args]
        unknown = [k for k in self.args if k not in tool.all_args()]
        if missing:
            probs.append(f"step {index}: {self.tool} is missing {', '.join(missing)}")
        if unknown:
            probs.append(f"step {index}: {self.tool} has no argument(s) {', '.join(unknown)}")
        if self.verify and self.verify.kind == "tool":
            vt = registry.get(self.verify.tool)
            if vt is None:
                probs.append(f"step {index}: verification tool '{self.verify.tool}' doesn't exist")
            elif callable(vt.risk) or int(vt.risk) != 0:
                probs.append(f"step {index}: verification must use a read-only (risk 0) tool, not {self.verify.tool}")
        return probs


@dataclass(frozen=True)
class RiskDecision:
    verdict: str          # allow | ask | deny
    level: int
    reason: str

    @classmethod
    def of(cls, decision) -> "RiskDecision":
        return cls(str(decision.verdict), int(decision.level), str(decision.reason))


@dataclass
class ApprovalGrant:
    id: int
    scope: str            # e.g. "mission:4:step:2" - a grant can't be used by another mission or step
    tool: str
    fingerprint: str
    created: float
    expires: float
    used_at: float | None = None
    revoked: bool = False
    granted_by: str = "user"

    def valid(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return not self.revoked and self.used_at is None and now < self.expires

    def matches(self, tool: str, args: dict | None, scope: str, now: float | None = None) -> bool:
        return self.valid(now) and self.tool == tool and self.scope == scope and self.fingerprint == fingerprint(tool, args)


@dataclass
class ExecutionResult:
    ok: bool
    output: str = ""
    error_kind: str = ""          # '' | denied | needs_approval | needs_choice | transient | error | timeout | cancelled | out_of_scope
    attempts: int = 0
    secs: float = 0.0
    data: dict | None = None      # needs_choice: {question, arg, options, labels} from actions.needs_choice

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class VerificationResult:
    status: str                   # passed | failed | unverified
    evidence: str = ""

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def to_dict(self) -> dict:
        return asdict(self)
