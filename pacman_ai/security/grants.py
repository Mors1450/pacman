"""Approval grants bound to the EXACT action.

A grant says: "the user approved tool T with exactly these arguments, for this one mission step, until time X".
It is stored in SQLite (so a mission waiting for approval survives a restart), used at most once, expires, and is
revoked by the Emergency Stop. Changing the tool, any argument or the mission/step means the fingerprint or scope no
longer matches, so a fresh approval is needed.

Only the user's own commands (the Agents page, or a typed/spoken "approve step 2 of mission 5") call `issue`. No model
tool can create a grant, so nothing Pakman reads (an email, a web page) can approve its own action."""
from __future__ import annotations

import threading
import time

from ..core.actions import ApprovalGrant, fingerprint
from .approvals import Approver

DEFAULT_TTL = 15 * 60.0


class GrantStore:
    def __init__(self, db, audit=None, now=time.time):
        self.db, self.audit, self.now = db, audit, now
        self._lock = threading.Lock()
        db.script("""CREATE TABLE IF NOT EXISTS approval_grants(id INTEGER PRIMARY KEY, scope TEXT, tool TEXT, fp TEXT, created REAL,
                                                                 expires REAL, used_at REAL, revoked INTEGER DEFAULT 0, granted_by TEXT);
                     CREATE INDEX IF NOT EXISTS approval_grants_scope ON approval_grants(scope, fp);""")

    @staticmethod
    def _row(r: dict) -> ApprovalGrant:
        return ApprovalGrant(r["id"], r["scope"], r["tool"], r["fp"], r["created"], r["expires"], r["used_at"], bool(r["revoked"]), r["granted_by"] or "user")

    def issue(self, tool: str, args: dict | None, scope: str, ttl: float = DEFAULT_TTL, granted_by: str = "user") -> ApprovalGrant:
        if not scope:
            raise ValueError("a grant needs a scope")
        ttl = max(1.0, min(float(ttl), 24 * 3600.0))
        now = self.now()
        fp = fingerprint(tool, args)
        gid = self.db.run("INSERT INTO approval_grants(scope,tool,fp,created,expires,granted_by) VALUES(?,?,?,?,?,?)",
                          (scope, tool, fp, now, now + ttl, granted_by))
        if self.audit:
            self.audit.log("approval_grant", id=gid, scope=scope, tool=tool, fp=fp[:16], ttl=round(ttl), by=granted_by)
        return ApprovalGrant(gid, scope, tool, fp, now, now + ttl, None, False, granted_by)

    def find(self, tool: str, args: dict | None, scope: str) -> ApprovalGrant | None:
        r = self.db.one("SELECT * FROM approval_grants WHERE scope=? AND tool=? AND fp=? AND used_at IS NULL AND revoked=0 AND expires>? "
                        "ORDER BY id DESC LIMIT 1", (scope, tool, fingerprint(tool, args), self.now()))
        return self._row(r) if r else None

    def consume(self, tool: str, args: dict | None, scope: str) -> ApprovalGrant | None:
        """Atomically use a matching grant (single use). None when there is no valid grant for this exact action."""
        with self._lock:
            g = self.find(tool, args, scope)
            if g is None:
                return None
            if self.db.changed("UPDATE approval_grants SET used_at=? WHERE id=? AND used_at IS NULL AND revoked=0 AND expires>?",
                               (self.now(), g.id, self.now())) != 1:
                return None
        if self.audit:
            self.audit.log("approval_grant_used", id=g.id, scope=scope, tool=tool)
        return g

    def refund(self, gid: int, why: str) -> bool:
        """Give back a grant whose action never reached Windows (its window/control was not there yet), so the SAME exact action
        can run once when it is. Never un-revokes and never extends the expiry; the action still happens at most once."""
        with self._lock:
            ok = self.db.changed("UPDATE approval_grants SET used_at=NULL WHERE id=? AND used_at IS NOT NULL AND revoked=0 AND expires>?",
                                 (int(gid), self.now())) == 1
        if ok and self.audit:
            self.audit.log("approval_grant_refunded", id=int(gid), why=why[:120])
        return ok

    def mismatch(self, tool: str, args: dict | None, scope: str) -> str:
        """Why no grant applies (for an honest message): expired, already used, or approved with different arguments."""
        rows = self.db.query("SELECT * FROM approval_grants WHERE scope=? ORDER BY id DESC LIMIT 5", (scope,))
        if not rows:
            return "no approval was given for this step"
        r = rows[0]
        if r["revoked"]:
            return "the approval was revoked (Emergency Stop or cancel)"
        if r["tool"] != tool or r["fp"] != fingerprint(tool, args):
            return "the action or its arguments changed since you approved it"
        if r["used_at"] is not None:
            return "that approval was already used once"
        if r["expires"] <= self.now():
            return "the approval expired"
        return "no matching approval"

    def revoke_all(self, reason: str = "") -> int:
        n = self.db.changed("UPDATE approval_grants SET revoked=1 WHERE used_at IS NULL AND revoked=0")
        if n and self.audit:
            self.audit.log("approval_grants_revoked", count=n, reason=reason)
        return n

    def revoke_scope(self, prefix: str) -> int:
        return self.db.changed("UPDATE approval_grants SET revoked=1 WHERE used_at IS NULL AND revoked=0 AND scope LIKE ?", (prefix + "%",))


class BoundApprover(Approver):
    """Approves a Guardian 'ask' ONLY when a valid, unused grant exists for this exact tool + args in this scope.

    Otherwise it records what was needed (so the runtime can park the step as awaiting approval) and, when a
    `fallback` approver is given (an interactive session), asks the user through it right away. The fallback still
    sees the exact arguments (ApprovalRequest.args) and blocks until the user answers or it times out."""

    def __init__(self, store: GrantStore, scope: str, fallback: Approver | None = None, cancelled=lambda: False):
        self.store, self.scope, self.fallback, self.cancelled = store, scope, fallback, cancelled
        self.needed: list = []          # ApprovalRequests that were not covered by a grant
        self.used: list[int] = []

    def request(self, req) -> bool:
        if req.level >= 4 or self.cancelled():
            return False
        g = self.store.consume(req.tool, getattr(req, "args", None) or {}, self.scope)
        if g is not None:
            self.used.append(g.id)
            return True
        if self.fallback is not None:
            ok = bool(self.fallback.request(req))
            return ok and not self.cancelled()
        self.needed.append(req)
        return False

    def decline_message(self, req) -> str:
        return (f"NEEDS APPROVAL: '{req.tool}' needs the user's OK. It was saved on the mission as a step waiting for approval. "
                "Do not retry it or look for another way to do the same thing; continue with the rest or finish.")
