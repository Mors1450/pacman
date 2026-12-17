"""Agent Control Center data (blueprint 255/256/516): one live card per team role, built ONLY from what the mission runtime
actually recorded (op_missions / op_steps / op_journal) and the standing-agent table. Nothing is animated or invented: an agent
with no recorded step is shown as idle.

Per-agent cost comes from the AI usage ledger rows tagged with the agent (core/usage.attributed around each mission step).
Calls a tool makes on threads of its own aren't tagged, so the figure can be lower than the true total, never invented."""
from __future__ import annotations

import json
import time

from ..util import redact, short
from .actions import MissionState as MS, StepState as SS
from .agent_team import ROLE_MANIFESTS

DAY = 86400.0


def _role_of(specialist: str) -> str:
    from . import specialists as SP
    try:
        return SP.get(specialist).role_id
    except ValueError:
        return "mission_director"


def _step_owner(spec: dict, mission_specialist: str) -> str:
    if spec.get("kind") == "delegate" and spec.get("specialist"):
        return _role_of(spec["specialist"])
    return _role_of(mission_specialist)


def _label(spec: dict) -> str:
    if spec.get("kind") == "delegate":
        return "sub-task: " + str(spec.get("task") or "")
    args = spec.get("args") or {}
    target = next((str(args[k]) for k in ("path", "name", "title", "url", "query", "app", "target", "src") if args.get(k)), "")
    return str(spec.get("tool") or "step") + (f" {target}" if target else "")   # the target only: never file contents or message text


def control_center(app, now: float | None = None) -> dict:
    now = now or time.time()
    db = app.db
    cards = {r.id: {"id": r.id, "name": r.name, "purpose": r.purpose, "state": "idle", "now": None, "waiting": [], "queued": 0,
                    "done_24h": 0, "failed_24h": 0, "verified_24h": 0, "secs_24h": 0.0, "last": None, "standing": 0,
                    "cost": "no AI calls recorded in 24 h", "cost_usd": 0.0, "tokens": 0, "ai_calls": 0} for r in ROLE_MANIFESTS}
    missions = {m["id"]: m for m in db.query("SELECT id, objective, specialist, status, created, updated FROM op_missions "
                                              "WHERE status NOT IN (?,?,?,?) OR updated>? ORDER BY id DESC LIMIT 200",
                                              (MS.COMPLETED, MS.PARTIAL, MS.CANCELLED, MS.FAILED, now - DAY))}
    active = {mid: m for mid, m in missions.items() if m["status"] not in MS.TERMINAL}
    director = cards["mission_director"]
    if active:
        director["state"] = "working" if any(m["status"] in (MS.RUNNING, MS.VERIFYING) for m in active.values()) else "waiting"
        lead = max(active.values(), key=lambda m: m["updated"] or 0)
        director["now"] = {"mission": lead["id"], "text": short(redact(lead["objective"]), 140), "status": lead["status"],
                           "for_secs": round(now - (lead["created"] or now))}
        director["queued"] = sum(1 for m in active.values() if m["status"] == MS.QUEUED)
    if missions:
        qs = ",".join("?" * len(missions))
        for s in db.query(f"SELECT * FROM op_steps WHERE mission_id IN ({qs}) ORDER BY mission_id, idx", tuple(missions)):
            m = missions[s["mission_id"]]
            try:
                spec = json.loads(s["spec"] or "{}")
            except ValueError:
                spec = {}
            card = cards.get(_step_owner(spec, m["specialist"]))
            if card is None:
                continue
            label = short(redact(_label(spec)), 140)
            st = s["status"]
            if st in (SS.RUNNING, SS.VERIFYING) and m["status"] not in MS.TERMINAL:
                card["state"] = "working"
                card["now"] = {"mission": m["id"], "step": s["idx"], "text": label, "status": st,
                               "for_secs": round(now - (s["started"] or now))}
            elif st == SS.AWAITING_APPROVAL:
                card["waiting"].append({"mission": m["id"], "step": s["idx"], "text": label})
                if card["state"] == "idle":
                    card["state"] = "waiting for your OK"
            elif st == SS.PENDING and m["status"] not in MS.TERMINAL:
                card["queued"] += 1
                if card["state"] == "idle":
                    card["state"] = "queued"
            ended = s["ended"] or 0
            if ended and ended > now - DAY and st in SS.FINISHED | {SS.UNCERTAIN}:
                card["done_24h"] += st == SS.DONE
                card["failed_24h"] += st in (SS.FAILED, SS.UNCERTAIN)
                ver = {}
                try:
                    ver = json.loads(s["verification"]) if s["verification"] else {}
                except ValueError:
                    pass
                card["verified_24h"] += ver.get("status") == "passed"
                if s["started"]:
                    card["secs_24h"] += max(0.0, ended - s["started"])
                if not card["last"] or ended > card["last"]["ts"]:
                    card["last"] = {"ts": ended, "text": label, "status": st, "verified": ver.get("status") or "not checked",
                                    "mission": m["id"]}
    try:
        for a in app.standing.list():
            card = cards.get(_role_of(a.get("specialist") or "researcher"))
            if card is not None and a.get("state") == "on":
                card["standing"] += 1
    except Exception:  # noqa: BLE001 - the page must render even if standing agents can't be read
        pass
    try:                                       # AI calls tagged with the agent that made them (core/usage.attributed)
        for r in db.query("SELECT agent, COUNT(*) AS n, COALESCE(SUM(cost),0) AS c, COALESCE(SUM(tin+tout),0) AS t, MAX(estimated) AS est "
                          "FROM ai_usage WHERE ts>? AND agent!='' GROUP BY agent", (now - DAY,)):
            card = cards.get(str(r["agent"]).split("|", 1)[0])
            if card is not None:
                card["ai_calls"] += int(r["n"])
                card["cost_usd"] += float(r["c"])
                card["tokens"] += int(r["t"])
    except Exception:  # noqa: BLE001 - older databases without the column: shown as nothing recorded
        pass
    for c in cards.values():
        c["secs_24h"] = round(c["secs_24h"], 1)
        if c["ai_calls"]:
            c["cost_usd"] = round(c["cost_usd"], 4)
            c["cost"] = (f"${c['cost_usd']:.4f}" if c["cost_usd"] else "free (local model)") + f" · {c['tokens']:,} tokens · {c['ai_calls']} AI call(s) in 24 h"
    feed = []
    for j in db.query("SELECT mission_id, step_id, ts, event FROM op_journal ORDER BY id DESC LIMIT 25"):
        feed.append({"ts": j["ts"], "mission": j["mission_id"], "event": str(j["event"]).replace("_", " ")})
    return {"agents": [cards[r.id] for r in ROLE_MANIFESTS], "active_missions": [
        {"id": m["id"], "objective": short(redact(m["objective"]), 140), "status": m["status"]} for m in active.values()],
        "feed": feed, "estop": bool(app.guardian.estopped)}
