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
from . import specialists as SP

DAY = 86400.0


def _model_steps(role_id: str) -> int | None:
    try:
        return SP.get(role_id).budget.max_steps
    except ValueError:                       # the Mission Director coordinates; it is not a delegated specialist
        return None


def _role_of(specialist: str) -> str:
    from . import specialists as SP
    try:
        return SP.get(specialist).role_id
    except ValueError:
        return "mission_director"


def _step_owner(spec: dict, mission_specialist: str) -> str:
    if spec.get("specialist"):                     # a hand-off, or a Mission Director tool step given to another role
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
                    "done_24h": 0, "failed_24h": 0, "verified_24h": 0, "secs_24h": 0.0, "actions_24h": 0, "last": None, "standing": 0,
                    "cost": "no AI calls recorded in 24 h", "cost_usd": 0.0, "tokens": 0, "ai_calls": 0,
                    "model": "", "last_model": "", "model_steps_per_task": _model_steps(r.id),
                    "published": [], "consumed_24h": 0, "reviews": [], "verdicts": [], "error": None}
             for r in ROLE_MANIFESTS}
    routes = app.cfg.get("brain.agent_routes", {}) or {}
    for rid, c in cards.items():                # the AI each agent WILL use: your per-agent choice, else task routing
        c["model"] = str(routes.get(rid) or "") or "automatic (task routing, privacy and budget rules)"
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
    boards: dict[int, list] = {mid: [] for mid in active}
    if missions:
        qs = ",".join("?" * len(missions))
        all_steps = db.query(f"SELECT * FROM op_steps WHERE mission_id IN ({qs}) ORDER BY mission_id, idx", tuple(missions))
        status_of = {(s["mission_id"], s["idx"]): s["status"] for s in all_steps}
        for s in all_steps:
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
            deps = [int(d) for d in (spec.get("depends_on") or []) if str(d).isdigit()]
            waiting_on = [d for d in deps if status_of.get((m["id"], d)) != SS.DONE]
            if m["id"] in boards:                                          # the mission's task board: owner, status, dependencies
                boards[m["id"]].append({"step": s["idx"], "owner": card["id"], "status": st, "depends_on": deps,
                                        "waiting_on": waiting_on if st == SS.PENDING else [], "text": label})
            if st in (SS.RUNNING, SS.VERIFYING) and m["status"] not in MS.TERMINAL:
                card["state"] = "working" if st == SS.RUNNING else "verifying"
                card["now"] = {"mission": m["id"], "step": s["idx"], "text": label, "status": st, "depends_on": deps,
                               "for_secs": round(now - (s["started"] or now))}
                if st == SS.VERIFYING and (spec.get("verify") or {}).get("kind") == "agent" and card["id"] != "verification_agent":
                    vc = cards["verification_agent"]           # the independent check runs as the Verification Agent (missionrt._agent_verify)
                    vc["state"] = "working"
                    vc["now"] = {"mission": m["id"], "step": s["idx"], "text": f"independently checking step {s['idx']} ({card['name']})",
                                 "status": "verifying", "depends_on": [s["idx"]], "for_secs": round(now - (s["started"] or now))}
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
                                    "evidence": short(redact(str(ver.get("evidence") or "")), 200), "mission": m["id"]}
                if st in (SS.FAILED, SS.UNCERTAIN) and (not card["error"] or ended > card["error"]["ts"]):
                    card["error"] = {"ts": ended, "mission": m["id"], "step": s["idx"], "text": short(redact(str(s["error"] or "")), 200)}
    try:
        for a in app.standing.list():
            card = cards.get(_role_of(a.get("specialist") or "researcher"))
            if card is not None and a.get("state") == "on":
                card["standing"] += 1
    except Exception:  # noqa: BLE001 - the page must render even if standing agents can't be read
        pass
    try:                                       # tool calls each agent actually made (missionrt 'step_actions' journal rows)
        for r in db.query("SELECT data FROM op_journal WHERE event='step_actions' AND ts>?", (now - DAY,)):
            try:
                d = json.loads(r["data"] or "{}")
            except ValueError:
                continue
            card = cards.get(str(d.get("role") or ""))
            if card is not None:
                card["actions_24h"] += int(d.get("n") or 0)
    except Exception:  # noqa: BLE001 - counts are a convenience; the page must render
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
    try:                                       # handoffs: what each agent published (with hash/verification) and consumed
        for a in db.query("SELECT id, mission_id, task_id, agent, name, sha256, verification, status, version, created FROM op_artifacts "
                          "WHERE created>? ORDER BY created DESC LIMIT 200", (now - DAY,)):
            card = cards.get(a["agent"])
            if card is not None and len(card["published"]) < 5:
                card["published"].append({"id": a["id"], "name": short(redact(a["name"]), 60), "mission": a["mission_id"], "step": a["task_id"],
                                          "sha256": a["sha256"][:12], "verification": a["verification"], "status": a["status"],
                                          "version": a["version"]})
        for u in db.query("SELECT agent, COUNT(*) AS n FROM op_artifact_uses WHERE ts>? AND ok=1 GROUP BY agent", (now - DAY,)):
            if u["agent"] in cards:
                cards[u["agent"]]["consumed_24h"] = int(u["n"])
        for r in db.query("SELECT id, mission_id, artifact_id, requested_by, reviewer, status FROM op_reviews WHERE status IN ('requested','routed')"):
            if r["reviewer"] in cards:
                cards[r["reviewer"]]["reviews"].append({"review": r["id"], "mission": r["mission_id"], "artifact": r["artifact_id"],
                                                        "from": r["requested_by"], "status": r["status"]})
        for r in db.query("SELECT id, mission_id, artifact_id, requested_by, reviewer, status, correction, updated FROM op_reviews "
                          "WHERE status IN ('approved','changes_requested') AND updated>? ORDER BY updated DESC LIMIT 100", (now - DAY,)):
            card = cards.get(r["reviewer"])
            if card is not None and len(card["verdicts"]) < 5:                 # review history: the recorded verdicts
                card["verdicts"].append({"review": r["id"], "mission": r["mission_id"], "artifact": r["artifact_id"], "for": r["requested_by"],
                                         "verdict": r["status"], "correction": r["correction"] or ""})
    except Exception:  # noqa: BLE001 - no artifact tables yet (fresh database): nothing to show
        pass
    try:                                       # the provider/model that actually answered each agent's most recent AI call
        for r in db.query("SELECT agent, provider, model, MAX(ts) AS ts FROM ai_usage WHERE agent!='' AND ts>? GROUP BY agent", (now - DAY,)):
            card = cards.get(str(r["agent"]).split("|", 1)[0])
            if card is not None:
                card["last_model"] = f"{r['provider']}" + (f":{r['model']}" if r["model"] else "")
    except Exception:  # noqa: BLE001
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
        {"id": m["id"], "objective": short(redact(m["objective"]), 140), "status": m["status"], "steps": boards.get(m["id"], [])}
        for m in active.values()],
        "feed": feed, "estop": bool(app.guardian.estopped)}
