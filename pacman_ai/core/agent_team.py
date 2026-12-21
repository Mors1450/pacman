"""Bounded seven-role mission coordination primitives.

This module defines the runtime contracts and dependency scheduler. It deliberately does not
invoke models or tools: execution remains in the existing orchestrator and every tool call
continues through Guardian, approvals, audit and Emergency Stop.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import wraps
import threading
from typing import Iterable


def _synchronized(method):
    """Serialize access to a MissionGraph, including nested scheduler operations."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


@dataclass(frozen=True)
class RoleManifest:
    id: str
    name: str
    purpose: str
    capabilities: tuple[str, ...]
    max_risk: str = "read"
    cloud_allowed: bool = False


ROLE_MANIFESTS: tuple[RoleManifest, ...] = (
    RoleManifest("mission_director", "Mission Director", "Plan goals, assign specialists and coordinate outcomes.",
                 ("plan", "delegate", "checkpoint", "coordinate")),
    RoleManifest("research_agent", "Research Agent", "Gather evidence, compare sources and preserve provenance.",
                 ("web.read", "document.read", "cite")),
    RoleManifest("software_engineer", "Software Engineer", "Inspect, edit and test code in approved workspaces.",
                 ("workspace.read", "workspace.write", "test.run"), "workspace_write"),
    RoleManifest("windows_operator", "Windows Operator", "Operate approved Windows apps, windows, files and devices.",
                 ("screen.read", "ui.read", "ui.act", "files.read", "files.write"), "approved_action"),
    RoleManifest("intelligence_analyst", "Intelligence Analyst", "Correlate logs, telemetry and evidence with uncertainty.",
                 ("logs.read", "telemetry.read", "analysis")),
    RoleManifest("memory_context", "Memory & Context Agent", "Retrieve relevant scoped context and propose memory updates.",
                 ("memory.read_scoped", "memory.propose"), "memory_proposal"),
    RoleManifest("verification_agent", "Verification Agent", "Independently verify observable postconditions and report evidence.",
                 ("evidence.read", "tests.read", "state.read")),
)

ROLE_BY_ID = {role.id: role for role in ROLE_MANIFESTS}
ROLE_ALIASES = {
    "mission_operator": "mission_director",
    "planner": "mission_director",
    "researcher": "research_agent",
    "screen_operator": "windows_operator",
    "computer_operator": "windows_operator",
    "vision_analyst": "intelligence_analyst",
    "music_operator": "windows_operator",
    "generalist": "mission_director",
}



def role_for_choice(choice_id: str) -> RoleManifest | None:
    """Resolve an existing specialist selector to its canonical seven-role contract."""
    canonical = ROLE_ALIASES.get(str(choice_id), str(choice_id))
    return ROLE_BY_ID.get(canonical)


@dataclass
class AgentTask:
    id: str
    role: str
    objective: str
    depends_on: tuple[str, ...] = ()
    status: str = "queued"
    attempts: int = 0
    max_attempts: int = 1
    result: str = ""
    evidence: tuple[str, ...] = ()
    error: str = ""
    retry_safe: bool = False
    parent_task_id: str = ""
    correlation_id: str = ""
    inputs: tuple[dict, ...] = ()
    expected_output: str = "text"
    warnings: tuple[str, ...] = ()
    confidence: float | None = None
    requires_verification: bool = False


class MissionGraph:
    """A deterministic, bounded dependency graph shared by specialist workers."""

    TERMINAL = frozenset({"done", "failed", "cancelled", "blocked"})

    def __init__(self, tasks: Iterable[AgentTask], max_concurrency: int = 3):
        self._lock = threading.RLock()
        if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int):
            raise ValueError("max_concurrency must be an integer")
        if not 1 <= max_concurrency <= 5:
            raise ValueError("max_concurrency must be between 1 and 5")
        self.max_concurrency = max_concurrency
        self.tasks: dict[str, AgentTask] = {}
        for task in tasks:
            if not isinstance(task, AgentTask):
                raise TypeError("tasks must contain AgentTask values")
            if not task.id or task.id in self.tasks:
                raise ValueError("task IDs must be non-empty and unique")
            if task.role not in ROLE_BY_ID:
                raise ValueError(f"unknown agent role: {task.role}")
            if not task.objective.strip():
                raise ValueError(f"task {task.id} has an empty objective")
            if task.max_attempts < 1:
                raise ValueError(f"task {task.id} max_attempts must be positive")
            if not isinstance(task.requires_verification, bool):
                raise ValueError(f"task {task.id} requires_verification must be a boolean")
            if task.status not in {"queued", "running", "interrupted", "done", "failed", "cancelled", "blocked", "verifying", "awaiting_approval"}:
                raise ValueError(f"task {task.id} has invalid status: {task.status}")
            self.tasks[task.id] = task
        self._validate_dependencies()
        self._validate_acyclic()

    def _validate_dependencies(self) -> None:
        for task in self.tasks.values():
            if task.id in task.depends_on:
                raise ValueError(f"task {task.id} cannot depend on itself")
            missing = set(task.depends_on) - self.tasks.keys()
            if missing:
                raise ValueError(f"task {task.id} has unknown dependencies: {sorted(missing)}")
            if len(set(task.depends_on)) != len(task.depends_on):
                raise ValueError(f"task {task.id} has duplicate dependencies")

    def _validate_acyclic(self) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(task_id: str) -> None:
            if task_id in visiting:
                raise ValueError("mission dependency graph contains a cycle")
            if task_id in visited:
                return
            visiting.add(task_id)
            for dep in self.tasks[task_id].depends_on:
                visit(dep)
            visiting.remove(task_id)
            visited.add(task_id)

        for task_id in self.tasks:
            visit(task_id)

    @_synchronized
    def refresh_dependencies(self) -> int:
        """Block descendants of failed/cancelled work and release them after dependencies recover."""
        changed = 0
        for task in self.tasks.values():
            dependency_states = [self.tasks[dep].status for dep in task.depends_on]
            if task.status == "queued" and any(state in {"failed", "cancelled", "blocked"} for state in dependency_states):
                task.status = "blocked"
                task.error = "blocked by an unsuccessful dependency"
                changed += 1
            elif task.status == "blocked" and all(state == "done" for state in dependency_states):
                task.status = "queued"
                task.error = ""
                changed += 1
        return changed

    @_synchronized
    def ready(self) -> list[AgentTask]:
        """Return dependency-satisfied tasks while respecting the concurrency ceiling."""
        self.refresh_dependencies()
        # Verification is still active work: it consumes a worker slot until the
        # independent check finishes, otherwise ready() can over-schedule agents.
        in_flight = sum(task.status in {"running", "verifying"} for task in self.tasks.values())
        slots = max(0, self.max_concurrency - in_flight)
        if slots == 0:
            return []
        ready = [
            task for task in self.tasks.values()
            if task.status == "queued"
            and all(self.tasks[dep].status == "done" for dep in task.depends_on)
        ]
        return ready[:slots]

    @_synchronized
    def start(self, task_id: str) -> AgentTask:
        task = self._get(task_id)
        if task.status != "queued":
            raise ValueError(f"task {task_id} is not queued")
        if task not in self.ready():
            raise ValueError(f"task {task_id} is not ready or concurrency limit is reached")
        task.status = "running"
        task.attempts += 1
        return task

    @_synchronized
    def finish(self, task_id: str, *, ok: bool, result: str = "", evidence: Iterable[str] = (),
               error: str = "", requires_verification: bool | None = None) -> AgentTask:
        """Record worker completion; keep dependencies blocked when the task requires independent verification."""
        task = self._get(task_id)
        if task.status != "running":
            raise ValueError(f"task {task_id} is not running")
        if requires_verification is not None and not isinstance(requires_verification, bool):
            raise TypeError("requires_verification must be a boolean")
        verify_required = task.requires_verification if requires_verification is None else requires_verification
        task.result = str(result)[:20000]
        task.evidence = tuple(str(item)[:500] for item in evidence)[:20]
        task.error = str(error)[:2000]
        task.status = ("verifying" if verify_required else "done") if ok else "failed"
        return task

    @_synchronized
    def begin_verification(self, task_id: str) -> AgentTask:
        """Move completed work into verification without treating the worker's claim as proof."""
        task = self._get(task_id)
        if task.status != "done":
            raise ValueError(f"task {task_id} must be done before verification")
        task.status = "verifying"
        return task

    @_synchronized
    def verify(self, task_id: str, *, passed: bool, evidence: Iterable[str] = (),
               warning: str = "") -> AgentTask:
        """Record an independent verification decision and its evidence."""
        task = self._get(task_id)
        if task.status != "verifying":
            raise ValueError(f"task {task_id} is not awaiting verification")
        task.evidence = tuple(str(item)[:500] for item in evidence)[:20]
        if passed:
            task.status, task.error = "done", ""
        else:
            task.status = "failed"
            task.error = str(warning or "independent verification failed")[:2000]
            task.warnings = tuple((*task.warnings, task.error))[-20:]
        return task

    @_synchronized
    def retry(self, task_id: str) -> AgentTask:
        task = self._get(task_id)
        if task.status not in {"failed", "interrupted"}:
            raise ValueError(f"task {task_id} is not failed or interrupted")
        if task.status == "interrupted" and not task.retry_safe:
            raise ValueError(f"task {task_id} needs review before retry because it is not marked retry-safe")
        if task.attempts >= task.max_attempts:
            raise ValueError(f"task {task_id} exhausted its retry budget")
        task.status, task.error = "queued", ""
        return task

    @_synchronized
    def cancel_pending(self) -> int:
        """Cancel queued work; running workers must receive cancellation from the host runtime."""
        count = 0
        for task in self.tasks.values():
            if task.status == "queued":
                task.status = "cancelled"
                count += 1
        self.refresh_dependencies()
        return count

    @_synchronized
    def handoff(self, task_id: str, *, inputs: Iterable[dict] = (), expected_output: str = "text",
                warnings: Iterable[str] = (), confidence: float | None = None) -> AgentTask:
        """Attach a bounded, serializable handoff without granting new tool permissions."""
        task = self._get(task_id)
        if task.status not in {"queued", "running", "verifying", "done", "failed"}:
            raise ValueError(f"task {task_id} cannot accept a handoff in status {task.status}")
        safe_inputs = []
        for item in inputs:
            if not isinstance(item, dict):
                raise TypeError("handoff inputs must be dictionaries")
            safe_inputs.append({str(k)[:80]: str(v)[:1000] for k, v in list(item.items())[:20]})
        value = None
        if confidence is not None:
            value = float(confidence)
            if not 0 <= value <= 1:
                raise ValueError("confidence must be between 0 and 1")
        task.inputs = tuple(safe_inputs[:20])
        task.expected_output = str(expected_output or "text")[:80]
        task.warnings = tuple(str(value)[:500] for value in warnings)[:20]
        if value is not None:
            task.confidence = value
        return task

    @_synchronized
    def snapshot(self) -> dict:
        return {
            "max_concurrency": self.max_concurrency,
            "tasks": [
                {"id": task.id, "role": task.role, "objective": task.objective,
                 "depends_on": list(task.depends_on), "status": task.status,
                 "attempts": task.attempts, "max_attempts": task.max_attempts,
                 "result": task.result, "evidence": list(task.evidence), "error": task.error,
                 "retry_safe": task.retry_safe, "parent_task_id": task.parent_task_id,
                 "correlation_id": task.correlation_id,
                 "inputs": [dict(item) for item in task.inputs],
                 "expected_output": task.expected_output,
                 "warnings": list(task.warnings), "confidence": task.confidence,
                 "requires_verification": task.requires_verification}
                for task in self.tasks.values()
            ],
        }

    @classmethod
    def from_snapshot(cls, snapshot: dict) -> "MissionGraph":
        """Restore a checkpoint; running work becomes interrupted, never silently re-executed.

        Checkpoints are internal state, not model output. Refuse malformed collection and
        counter fields rather than quietly dropping dependencies or handoff evidence.
        """
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("tasks"), list):
            raise ValueError("invalid mission graph snapshot")
        concurrency = snapshot.get("max_concurrency", 3)
        if isinstance(concurrency, bool) or not isinstance(concurrency, int):
            raise ValueError("invalid mission graph snapshot: max_concurrency must be an integer")
        restored = []
        for index, item in enumerate(snapshot["tasks"], 1):
            if not isinstance(item, dict):
                raise ValueError(f"invalid task checkpoint {index}: expected an object")

            for field in ("id", "role", "objective", "status", "result", "error",
                          "parent_task_id", "correlation_id", "expected_output"):
                if field in item and not isinstance(item[field], str):
                    raise ValueError(f"invalid task checkpoint {index}: {field} must be text")

            for field in ("depends_on", "evidence", "warnings"):
                values = item.get(field, [])
                if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                    raise ValueError(f"invalid task checkpoint {index}: {field} must be a list of text values")

            inputs = item.get("inputs", [])
            if not isinstance(inputs, list) or any(not isinstance(value, dict) for value in inputs):
                raise ValueError(f"invalid task checkpoint {index}: inputs must be a list of objects")

            for field, default, minimum in (("attempts", 0, 0), ("max_attempts", 1, 1)):
                value = item.get(field, default)
                if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                    raise ValueError(f"invalid task checkpoint {index}: {field} must be an integer >= {minimum}")

            confidence = item.get("confidence")
            if confidence is not None and (
                isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                or not 0 <= confidence <= 1
            ):
                raise ValueError(f"invalid task checkpoint {index}: confidence must be between 0 and 1")

            status = item.get("status", "queued")
            if status == "running":
                status = "interrupted"
            restored.append(AgentTask(
                id=item.get("id", ""),
                role=item.get("role", ""),
                objective=item.get("objective", ""),
                depends_on=tuple(item.get("depends_on", [])),
                status=status,
                attempts=item.get("attempts", 0),
                max_attempts=item.get("max_attempts", 1),
                result=item.get("result", ""),
                evidence=tuple(item.get("evidence", [])),
                error=item.get("error", ""),
                retry_safe=item.get("retry_safe") is True,
                parent_task_id=item.get("parent_task_id", ""),
                correlation_id=item.get("correlation_id", ""),
                inputs=tuple(dict(value) for value in inputs),
                expected_output=item.get("expected_output", "text"),
                warnings=tuple(str(value)[:500] for value in item.get("warnings", [])[:20]),
                confidence=float(confidence) if confidence is not None else None,
                requires_verification=item.get("requires_verification") is True,
            ))
        return cls(restored, max_concurrency=concurrency)

    def _get(self, task_id: str) -> AgentTask:
        try:
            return self.tasks[task_id]
        except KeyError as exc:
            raise ValueError(f"unknown task: {task_id}") from exc
