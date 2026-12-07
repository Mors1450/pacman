"""Approval dialogs. Anything the Guardian marks as 'ask' goes through an Approver.

* CLIApprover   - interactive prompt in the terminal (chat mode)
* DenyApprover  - always says no (API / unattended callers)
* ApprovalBroker - queues requests so the dashboard, CLI or API can answer; times out to DENY
"""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field

LEVEL_NAMES = {0: "read-only", 1: "low", 2: "medium", 3: "HIGH", 4: "CRITICAL"}


@dataclass
class ApprovalRequest:
    tool: str
    summary: str
    level: int
    reason: str
    source: str = "user"
    task_id: int | None = None
    id: int = 0
    created: float = field(default_factory=time.time)
    result: bool | None = None
    remember: bool = False
    args: dict = field(default_factory=dict)         # the exact (cleaned) arguments, so a deferred action can be replayed after approval


class Approver:
    def request(self, req: ApprovalRequest) -> bool:  # pragma: no cover - interface
        raise NotImplementedError


class DenyApprover(Approver):
    def request(self, req: ApprovalRequest) -> bool:
        return False


class CLIApprover(Approver):
    def __init__(self, permissions=None):
        self.permissions = permissions

    def request(self, req: ApprovalRequest) -> bool:
        print(f"\n\033[1;33m⚠  APPROVAL NEEDED\033[0m  [{LEVEL_NAMES.get(req.level, req.level)} risk]")
        print(f"   action : {req.tool}")
        print(f"   detail : {req.summary}")
        print(f"   why    : {req.reason}")
        opts = "[y]es / [n]o" + (" / [a]lways this session" if req.level <= 2 and self.permissions else "")
        try:
            ans = input(f"   {opts} > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        if ans == "a" and req.level <= 2 and self.permissions:
            self.permissions.grant(req.tool)
            return True
        return ans in ("y", "yes")


class ApprovalBroker(Approver):
    """Blocks the requesting thread until some UI resolves the request (or the timeout hits)."""

    def __init__(self, cfg, bus, permissions, audit=None, notify=None):
        self.cfg, self.bus, self.permissions, self.audit, self.notify = cfg, bus, permissions, audit, notify
        self._ids = itertools.count(1)
        self._pending: dict[int, tuple[ApprovalRequest, threading.Event]] = {}
        self._lock = threading.Lock()

    def request(self, req: ApprovalRequest) -> bool:
        req.id = next(self._ids)
        ev = threading.Event()
        with self._lock:
            self._pending[req.id] = (req, ev)
        self.bus.publish("approval_request", id=req.id, tool=req.tool, summary=req.summary,
                         level=req.level, reason=req.reason)
        if self.notify:
            try:
                self.notify("Pakman needs your approval", f"{req.tool}: {req.summary[:100]}")
            except Exception:
                pass
        timeout = float(self.cfg.get("security.approval_timeout", 120))
        ev.wait(timeout)
        with self._lock:
            self._pending.pop(req.id, None)
        approved = bool(req.result)  # None (timeout) -> False
        if req.result is None and self.audit:
            self.audit.log("approval_timeout", tool=req.tool, id=req.id)
        self.bus.publish("approval_done", id=req.id, approved=approved)
        return approved

    def pending(self) -> list[ApprovalRequest]:
        with self._lock:
            return [r for r, _ in self._pending.values()]

    def cancel_all(self) -> int:
        """Deny every pending approval when the user presses Stop; no deferred action can run afterward."""
        with self._lock:
            ids = list(self._pending)
        return sum(1 for req_id in ids if self.resolve(req_id, False))

    def resolve(self, req_id: int, approve: bool, remember: bool = False) -> bool:
        with self._lock:
            item = self._pending.get(req_id)
        if not item:
            return False
        req, ev = item
        req.result, req.remember = approve, remember
        if approve and remember and req.level <= 2:
            self.permissions.grant(req.tool)
        if self.audit:
            self.audit.log("approval", id=req_id, tool=req.tool, approved=approve, remember=remember)
        ev.set()
        return True
