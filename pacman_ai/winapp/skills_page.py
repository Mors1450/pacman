"""Back end of the Skills page (skill registry + MCP servers). Every action here is a real call into pacman_ai.skillhub; a click on the
page is the user's own explicit choice, and each change is written to the audit log by the hub/manager itself."""
from __future__ import annotations

import json

from ..util import redact, short


def view(app) -> dict:
    hub, mcp = app.skillhub, app.mcp
    skills = []
    for r in hub.rows():
        man = json.loads(r["manifest"])
        prov = json.loads(r["provenance"] or "{}")
        skills.append({"name": r["name"], "version": r["version"], "kind": r["kind"], "enabled": bool(r["enabled"]),
                       "trusted": r["trusted"] or "unverified source", "description": short(man.get("description", ""), 240),
                       "permissions": man.get("permissions") or [], "source": short(prov.get("source", ""), 200),
                       "commit": prov.get("commit", ""), "hash": r["hash"], "uses": r["uses"],
                       "can_rollback": bool(json.loads(r["history"] or "[]")),
                       "params": {k: v.get("type", "string") for k, v in (man.get("params") or {}).items()}})
    return {"skills": skills, "samples": hub.samples(), "mcp": mcp.status(),
            "note": "Skills only reach the tools they declare; Guardian still checks every step. Code skills run in the Windows sandbox "
                    "and ask each time. MCP servers start only after you approve their exact program and arguments."}


def action(app, b: dict) -> dict:
    from ..skillhub.mcp import McpError
    try:
        return _action(app, b)
    except McpError as e:                                  # a server that won't start/answer is a normal, reportable outcome
        return {"ok": False, "message": redact(str(e))[:600]}


def _action(app, b: dict) -> dict:
    hub, mcp = app.skillhub, app.mcp
    act = str(b.get("action") or "")
    name = str(b.get("name") or "").strip()
    if act == "inspect":
        rep = hub.inspect(str(b.get("source") or ""))
        return {"ok": not rep.get("errors"), "review": hub.review_text(rep), "hash": rep.get("hash", "") if not rep.get("errors") else "",
                "source": rep.get("source", "")}
    if act == "install":
        return {"ok": True, "message": hub.install(str(b.get("source") or ""), str(b.get("hash") or ""))}
    if act in ("enable", "disable"):
        return {"ok": True, "message": hub.set_enabled(name, act == "enable")}
    if act == "uninstall":
        return {"ok": True, "message": hub.uninstall(name)}
    if act == "rollback":
        return {"ok": True, "message": hub.rollback(name)}
    if act == "test":
        ok, out = hub.test(name)
        return {"ok": ok, "message": redact(out)[:4000]}
    if act == "show":
        return {"ok": True, "message": redact(hub.show(name))[:6000]}
    if act == "mcp_add":
        return {"ok": True, "message": mcp.add(name, str(b.get("command") or ""), str(b.get("args") or "[]"), str(b.get("env") or "{}"),
                                               str(b.get("cwd") or ""), b.get("timeout") or 30)}
    if act == "mcp_approve":
        return {"ok": True, "message": mcp.approve(name)}
    if act == "mcp_revoke":
        return {"ok": True, "message": mcp.revoke(name)}
    if act in ("mcp_enable", "mcp_disable"):
        return {"ok": True, "message": mcp.set_enabled(name, act == "mcp_enable")}
    if act == "mcp_remove":
        return {"ok": True, "message": mcp.remove(name)}
    if act == "mcp_tools":
        return {"ok": True, "message": redact(mcp.list_text(name))[:8000]}
    if act == "mcp_policy":
        return {"ok": True, "message": mcp.set_policy(name, str(b.get("tool") or ""), str(b.get("policy") or ""))}
    raise ValueError("unknown skills action")
