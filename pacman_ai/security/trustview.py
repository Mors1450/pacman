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


def stop_all_work(app, reason: str) -> dict:
    """Stop every piece of agent work WITHOUT the Emergency Stop lock: operator missions (queued, running, waiting), background
    agent jobs (queued ones cancelled, running ones told to stop) and team missions. Pakman stays usable; nothing resumes
    by itself. Returns counts."""
    out = {"missions": 0, "agent_jobs": 0, "team_missions": 0}
    try:
        out["missions"] = app.opmissions.cancel_all(reason)
    except Exception:  # noqa: BLE001 - one part failing never keeps the rest running
        pass
    try:
        bg = app.background
        out["agent_jobs"] = bg.cancel_queued(reason)
        with bg._lock:
            running = [b for b, j in bg.jobs.items() if j.get("status") == "running"]
        for b in running:
            bg.cancel(b)
        out["agent_jobs"] += len(running)
    except Exception:  # noqa: BLE001
        pass
    try:
        out["team_missions"] = app.missions.cancel_all()
    except Exception:  # noqa: BLE001
        pass
    try:
        app.orchestrator.cancel_all()                        # whatever a model loop is doing right now stops at its next step
    except Exception:  # noqa: BLE001
        pass
    return out


def revoke_all(app, reason: str = "user", stop_work: bool = False) -> dict:
    """Take back every grant at once - and with stop_work, stop all agent work too (blueprint 455: one click). Returns what was
    revoked/stopped, per kind, and audits it."""
    perms = app.permissions
    session = perms.granted()
    perms.clear_grants()
    allow = sorted(p for p, v in perms.all().items() if v == "allow")
    for p in allow:
        perms.unset(p)
    steps = app.grants.revoke_all(reason) if getattr(app, "grants", None) is not None else 0
    tasks = app.broker.revoke_task_trust()
    done = {"session_tools": len(session), "always_allow": len(allow), "step_grants": steps, "task_trust": tasks}
    if stop_work:
        done.update(stop_all_work(app, f"trust revoked ({reason})"))
    app.audit.log("trust_revoked_all", reason=reason, **done, allow_rules=allow)
    return done
