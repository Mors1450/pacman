"""Everything Pakman is currently trusted to do without asking, in one place, and one switch to take it all back
(blueprint items 454/455). Read from the real stores; nothing here is invented or cached.

Revoke-all takes back GRANTS (things that let Pakman skip a question). It keeps your restrictions ("ask"/"deny" rules)
and does not unpair phones or remove connectors - those have their own controls and are listed so you can find them."""
from __future__ import annotations

import time


def overview(app) -> dict:
    now = time.time()
    perms = app.permissions
    out = {
        "session_tools": perms.granted(),
        "always_allow": sorted(p for p, v in perms.all().items() if v == "allow"),
        "restrictions": sorted(f"{p}: {v}" for p, v in perms.all().items() if v in ("ask", "deny")),
        "step_grants": [],
        "task_trust": [round(t - now) for t in app.broker.task_trust_expiries()],
        "autonomy": app.cfg.get("security.autonomy"),
        "elsewhere": [],
    }
    grants = getattr(app, "grants", None)
    if grants is not None:
        rows = app.db.query("SELECT id, scope, tool, expires FROM approval_grants WHERE used_at IS NULL AND revoked=0 AND expires>? "
                            "ORDER BY expires", (now,))
        out["step_grants"] = [{"id": r["id"], "tool": r["tool"], "scope": r["scope"], "seconds_left": round(r["expires"] - now)} for r in rows]
    try:
        devs = app.remote.devices() if getattr(app, "remote", None) is not None else []
        if devs:
            out["elsewhere"].append(f"{len(devs)} paired phone(s) on the Wi-Fi companion - unpair them on the Companion page")
    except Exception:  # noqa: BLE001
        pass
    try:
        chats = app.phone.chats() if getattr(app, "phone", None) is not None else []
        if chats:
            out["elsewhere"].append(f"{len(chats)} paired Telegram chat(s) - Phone page")
    except Exception:  # noqa: BLE001
        pass
    out["total"] = (len(out["session_tools"]) + len(out["always_allow"]) + len(out["step_grants"]) + len(out["task_trust"]))
    return out


def revoke_all(app, reason: str = "user") -> dict:
    """Take back every grant at once. Returns what was revoked, per kind, and audits it."""
    perms = app.permissions
    session = perms.granted()
    perms.clear_grants()
    allow = sorted(p for p, v in perms.all().items() if v == "allow")
    for p in allow:
        perms.unset(p)
    steps = app.grants.revoke_all(reason) if getattr(app, "grants", None) is not None else 0
    tasks = app.broker.revoke_task_trust()
    done = {"session_tools": len(session), "always_allow": len(allow), "step_grants": steps, "task_trust": tasks}
    app.audit.log("trust_revoked_all", reason=reason, **done, allow_rules=allow)
    return done
