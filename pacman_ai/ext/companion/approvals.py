"""Approvals answered on the phone.

Every approval a remote device sees is bound to ONE pending request: a random id, the device it was shown to, a digest of the
exact tool + arguments, and an expiry. Approving needs all three to match, and a "remember / always allow" choice is never
offered remotely. Unanswered approvals expire into DENY. Emergency Stop and device revocation deny everything still waiting.
"""
from __future__ import annotations

import secrets
import threading
import time

from ...security.approvals import ApprovalRequest, Approver
from ...util import redact, short
from .policy import args_digest, can_approve_remotely


class ApprovalHub:
    def __init__(self, cfg, audit, bus=None, clock=time.time):
        self.cfg, self.audit, self.bus, self.clock = cfg, audit, bus, clock
        self._p: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.active = None                                              # fn(device) -> bool: a revoked device can't approve anything

    def open(self, device: str, req: ApprovalRequest, ttl: float) -> dict | None:
        """Register a request waiting for this device. None if the device may not approve it at all."""
        ok, why = can_approve_remotely(req.tool, req.level, self.cfg)
        if ok and self.active is not None and not self.active(device):
            ok, why = False, "this device is no longer paired"
        if not ok:
            self.audit.log("remote_approval_refused", device=device, tool=req.tool, level=req.level, reason=why)
            return None
        now = self.clock()
        rec = {"id": secrets.token_urlsafe(9), "device": device, "tool": req.tool, "summary": short(redact(req.summary), 300),
               "reason": short(redact(req.reason), 200), "level": int(req.level), "digest": args_digest(req.tool, req.args),
               "created": now, "expires": now + float(ttl), "code": f"{secrets.randbelow(9000) + 1000}",
               "event": threading.Event(), "result": None}
        with self._lock:
            self._p[rec["id"]] = rec
        self.audit.log("remote_approval_asked", device=device, id=rec["id"], tool=req.tool, level=req.level, digest=rec["digest"])
        if self.bus:
            self.bus.publish("remote_approval", device=device, id=rec["id"], tool=req.tool)
        return rec

    def wait(self, rec: dict) -> bool:
        rec["event"].wait(max(0.0, rec["expires"] - self.clock()))
        with self._lock:
            self._p.pop(rec["id"], None)
        if rec["result"] is None:
            self.audit.log("remote_approval_expired", device=rec["device"], id=rec["id"], tool=rec["tool"])
        return rec["result"] is True

    def resolve(self, device: str, rid: str, approve: bool, digest: str | None = None, via: str = "") -> tuple[bool, str]:
        with self._lock:
            rec = self._p.get(str(rid))
            if not rec or rec["device"] != device:
                return False, "no such approval waiting for this device"
            if self.clock() > rec["expires"]:
                return False, "that approval expired"
            if digest is not None and digest != rec["digest"]:
                return False, "that approval was for a different action"
            if rec["result"] is not None:
                return False, "already answered"
            rec["result"] = bool(approve)
        self.audit.log("remote_approval", device=device, id=rid, tool=rec["tool"], approved=bool(approve), digest=rec["digest"], via=via)
        rec["event"].set()
        return True, "approved" if approve else "denied"

    def find_by_code(self, device: str, code: str) -> dict | None:
        with self._lock:
            return next((r for r in self._p.values() if r["device"] == device and r["result"] is None and r["code"] == code), None)

    def latest(self, device: str) -> dict | None:
        with self._lock:
            mine = [r for r in self._p.values() if r["device"] == device and r["result"] is None]
        return max(mine, key=lambda r: r["created"]) if mine else None

    def pending(self, device: str | None = None) -> list[dict]:
        now = self.clock()
        with self._lock:
            recs = [r for r in self._p.values() if (device is None or r["device"] == device) and r["result"] is None and r["expires"] > now]
        return [{k: r[k] for k in ("id", "tool", "summary", "reason", "level", "digest")} | {"expires_in": int(r["expires"] - now)}
                for r in sorted(recs, key=lambda r: r["created"])]

    def deny_all(self, device: str | None = None, why: str = "") -> int:
        with self._lock:
            recs = [r for r in self._p.values() if (device is None or r["device"] == device) and r["result"] is None]
            for r in recs:
                r["result"] = False
        for r in recs:
            r["event"].set()
        if recs:
            self.audit.log("remote_approvals_denied", count=len(recs), device=device or "*", why=why)
        return len(recs)


class RemoteApprover(Approver):
    """The approver used for requests that came from one paired device: it asks THAT device, nobody else."""

    def __init__(self, hub: ApprovalHub, device: str, ttl: float, notify=None):
        self.hub, self.remote_device, self.ttl, self.notify = hub, device, ttl, notify

    def request(self, req: ApprovalRequest) -> bool:
        rec = self.hub.open(self.remote_device, req, self.ttl)
        if rec is None:
            return False
        if self.notify:
            try:
                self.notify(rec)
            except Exception:  # noqa: BLE001 - a failed notification must not approve anything
                pass
        return self.hub.wait(rec)

    def decline_message(self, req: ApprovalRequest) -> str:
        ok, why = can_approve_remotely(req.tool, req.level, self.hub.cfg)
        if not ok:
            return f"Not allowed from the phone: {why}. Do not retry; tell the user to do this at the PC."
        return ("The user declined (or did not answer) the approval on their phone. Do not retry the same action; "
                "suggest an alternative or ask the user.")
