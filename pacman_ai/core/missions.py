"""Parallel missions: split one big goal into independent parts, work on them at the same time, then merge the results.

  "research three laptops and compare them"  ->  part 1: laptop A, part 2: laptop B, part 3: laptop C  -> one comparison

Each part is an ordinary background task, so every safety rule still applies to every part: the Guardian checks each tool call,
risky actions still ask you, the emergency stop halts all parts, and parts cannot start more missions (no runaway fan-out).
Parts are capped (default 5) and run `automation.background` workers at a time (default 3)."""
from __future__ import annotations

import json
import re
import threading
import time

from ..util import short
from .agents import AgentDirector
from .agent_team import role_for_choice

MAX_PARTS = 5


def split_parts(goal: str) -> list[str]:
    """Deterministic split for goals the user already listed: lines / numbered items / ';' / 'and' lists after a colon."""
    g = goal.strip()
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", l).strip() for l in g.splitlines() if l.strip()]
    if len(lines) >= 2:
        return lines[:MAX_PARTS]
    if ";" in g:
        parts = [p.strip() for p in g.split(";") if p.strip()]
        if len(parts) >= 2:
            return parts[:MAX_PARTS]
    return []


def parse_plan(text: str) -> list[str]:
    m = re.search(r"\{.*\}|\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return []
    parts = obj.get("parts") if isinstance(obj, dict) else obj
    if not isinstance(parts, list):
        return []
    return [str(p).strip() for p in parts if isinstance(p, (str, int, float)) and str(p).strip()][:MAX_PARTS]


class Missions:
    def __init__(self, db, background, router, bus, notifier=None):
        self.db, self.bg, self.router, self.bus, self.notifier = db, background, router, bus, notifier
        self.agent_director = AgentDirector()
        self._lock = threading.RLock()                     # re-entrant: _persist takes it, and callers may already hold it
        self.live: dict[int, dict] = {}
        db.script("""CREATE TABLE IF NOT EXISTS missions(id INTEGER PRIMARY KEY, goal TEXT, status TEXT, result TEXT, parts TEXT, ts REAL);""")
        # A running worker lives only in this process. On restart its job ID is stale;
        # preserve completed parts and mark only unfinished work as resumable.
        for row in db.query("SELECT id, status, parts FROM missions WHERE status='running'"):
            saved = self._decode_parts(row["parts"], row["status"])
            for part in saved:
                if part.get("status") in ("running", "queued"):
                    part["status"] = "interrupted"
                    part["checkpoint"] = "interrupted"
                    part["bid"] = None
            db.run("UPDATE missions SET status='interrupted', parts=? WHERE id=?",
                   (json.dumps(saved), row["id"]))
        bus.subscribe(self._on_event)

    @staticmethod
    def _decode_parts(raw, mission_status="running") -> list[dict]:
        try:
            values = json.loads(raw or "[]")
        except (TypeError, ValueError):
            values = []
        out = []
        for item in values if isinstance(values, list) else []:
            if isinstance(item, str):
                out.append({"prompt": item, "bid": None, "status": "interrupted" if mission_status == "running" else mission_status,
                            "result": "", "attempts": 0, "checkpoint": "interrupted"})
            elif isinstance(item, dict) and str(item.get("prompt", "")).strip():
                part = {"prompt": str(item["prompt"]), "bid": item.get("bid"), "status": str(item.get("status", "queued")),
                        "result": str(item.get("result", "")), "attempts": int(item.get("attempts", 0) or 0),
                        "checkpoint": str(item.get("checkpoint", item.get("status", "queued"))),
                        "retry_safe": item.get("retry_safe") is True,
                        "specialist_id": str(item.get("specialist_id", "")),
                        "role_id": str(item.get("role_id", "")), "role_name": str(item.get("role_name", ""))}
                out.append(part)
        return out

    def _persist(self, mission: dict) -> None:
        with self._lock:                                    # read-and-write together: a late writer can never put "running" back over "done"
            self.db.run("UPDATE missions SET status=?, result=?, parts=? WHERE id=?",
                        (mission["status"], mission.get("result", "")[:20000],
                         json.dumps(mission["parts"], ensure_ascii=False), mission["id"]))

    # ---- planning
    def plan(self, goal: str) -> list[str]:
        parts = split_parts(goal)
        if parts:
            return parts
        try:
            comp = self.router.complete(
                [{"role": "user", "content": f"Goal: {goal}\n\nSplit this into 2 to {MAX_PARTS} INDEPENDENT sub-tasks that can be done at the same time "
                                             "(no part may need another part's result). Each must be a complete, self-contained instruction. "
                                             'Reply with JSON only: {"parts": ["...", "..."]}. If it cannot be split, reply {"parts": []}.'}],
                "You break big goals into independent parallel tasks. Reply with JSON only.", hint="simple", json_mode=True, max_tokens=600)
            parts = parse_plan(comp.text) if comp.backend != "offline" else []
        except Exception:  # noqa: BLE001
            parts = []
        return parts

    # ---- running
    def start(self, goal: str, parts: list[str] | None = None) -> dict:
        if threading.current_thread().name.startswith("pacman-bg"):
            raise RuntimeError("a mission part can't start another mission")
        goal = goal.strip()
        if not goal:
            raise ValueError("what's the goal?")
        parts = [p for p in (parts or self.plan(goal)) if p.strip()][:MAX_PARTS]
        if len(parts) < 2:
            parts = [goal]                                       # not splittable: run as one background task
        saved_parts = [{"prompt": p, "bid": None, "status": "queued", "result": "", "attempts": 0,
                        "checkpoint": "queued", "retry_safe": False} for p in parts]
        mid = self.db.run("INSERT INTO missions(goal,status,result,parts,ts) VALUES (?,?,?,?,?)",
                          (goal[:500], "running", "", json.dumps(saved_parts), time.time()))
        m = {"id": mid, "goal": goal, "parts": saved_parts, "status": "running", "result": ""}
        with self._lock:
            self.live[mid] = m
        self._launch(m, saved_parts)
        self._check_done(m)
        return {"id": mid, "parts": parts}

    def _launch(self, mission: dict, parts: list[dict]) -> int:
        launched = 0
        for part in parts:
            if not part.get("role_id"):
                # Background workers run without conversation history; use the same profile inputs as
                # Orchestrator so the displayed owner matches the specialist actually selected at runtime.
                profile = self.router.profile(part["prompt"], False, 0)
                choice = self.agent_director.select(part["prompt"], profile, False)
                role = role_for_choice(choice.id)
                part["specialist_id"] = choice.id
                if role is not None:
                    part["role_id"], part["role_name"] = role.id, role.name
            if part["status"] != "queued" and not (part["status"] == "interrupted" and part.get("retry_safe") is True):
                continue
            part["status"], part["checkpoint"], part["bid"] = "running", "launched", None
            part["attempts"] = int(part.get("attempts", 0)) + 1
            part["started_at"] = time.time()
            self._persist(mission)
            try:
                part["bid"] = self.bg.start(part["prompt"], source="background")
                launched += 1
            except Exception as exc:  # one worker launch failure must not discard the other checkpoints
                part["status"], part["checkpoint"] = "failed", "launch_failed"
                part["result"] = f"{type(exc).__name__}: {exc}"[:1000]
            self._persist(mission)
        # Reconcile workers that completed before their event subscription observed the ID.
        for part in parts:
            self._sync(part)
        self._persist(mission)
        return launched

    def resume(self, mid: int, retry_failed: bool = False, retry_interrupted: bool = False) -> str:
        """Resume queued/safe interrupted parts; retrying unsafe interrupted work requires explicit user intent."""
        mission = self.live.get(int(mid))
        if mission is None:
            row = self.db.one("SELECT * FROM missions WHERE id=?", (int(mid),))
            if not row:
                return f"No mission #{mid}."
            mission = {"id": row["id"], "goal": row["goal"], "status": row["status"],
                       "result": row["result"], "parts": self._decode_parts(row["parts"], row["status"])}
            with self._lock:
                self.live[int(mid)] = mission
        if mission["status"] == "running":
            # A same-process worker may still be active; do not duplicate it.
            for part in mission["parts"]:
                job = self.bg.jobs.get(part.get("bid"))
                if part["status"] == "running" and job and job.get("status") == "running":
                    return f"Mission #{mid} is already running."
                if part["status"] == "running" and not job:
                    part["status"], part["checkpoint"], part["bid"] = "interrupted", "interrupted", None
        if retry_failed:
            for part in mission["parts"]:
                if part["status"] == "failed":
                    part["status"], part["checkpoint"], part["bid"] = "queued", "retry_queued", None
                    part["result"] = ""
        if retry_interrupted:
            for part in mission["parts"]:
                if part["status"] == "interrupted":
                    part["status"], part["checkpoint"], part["bid"] = "queued", "retry_explicitly_requested", None
        pending = [p for p in mission["parts"] if p["status"] == "queued" or
                   (p["status"] == "interrupted" and p.get("retry_safe") is True)]
        if not pending:
            notes = []
            if any(p["status"] == "failed" for p in mission["parts"]):
                notes.append("failed parts need retry_failed=true")
            if any(p["status"] == "interrupted" for p in mission["parts"]):
                notes.append("interrupted parts may have already performed actions; review them and pass retry_interrupted=true to rerun")
            suffix = " " + "; ".join(notes) + "." if notes else ""
            if any(p["status"] == "interrupted" for p in mission["parts"]) and mission["status"] == "running":
                mission["status"] = "interrupted"
                self._persist(mission)
            return f"Mission #{mid} has no safe unfinished parts to resume.{suffix}"
        mission["status"] = "running"
        mission["result"] = ""
        launched = self._launch(mission, pending)
        self._persist(mission)
        self._check_done(mission)
        kinds = ["unfinished"] if not retry_failed else ["unfinished/failed"]
        if retry_interrupted:
            kinds.append("explicitly retried interrupted")
        kind = " and ".join(kinds)
        return f"Resumed mission #{mid}: restarted {launched} {kind} part(s); completed checkpoints were preserved."



    def _sync(self, part: dict) -> None:
        job = self.bg.jobs.get(part.get("bid"))
        if job and job["status"] != "running":
            part["status"], part["result"] = job["status"], job["result"]
            part["checkpoint"] = "completed" if job["status"] == "done" else "failed"
            part["finished_at"] = time.time()

    def _on_event(self, ev: dict) -> None:
        if ev.get("kind") != "background_done":
            return
        with self._lock:
            ms = [m for m in self.live.values() if m["status"] == "running"]
        for m in ms:
            hit = False
            for part in m["parts"]:
                if part["bid"] == ev.get("id"):
                    self._sync(part)
                    hit = True
            if hit:
                self._persist(m)
                self._check_done(m)

    def _check_done(self, m: dict) -> None:
        with self._lock:
            if m["status"] != "running" or m.get("_finishing") or any(p["status"] in ("running", "queued", "interrupted") for p in m["parts"]):
                return
            m["_finishing"] = True                          # only one worker merges, even if two finish at the same moment
            ok = sum(1 for p in m["parts"] if p["status"] == "done")
            final = "done" if ok == len(m["parts"]) else ("failed" if ok == 0 else "partial")
        result = self._merge(m)
        with self._lock:                                    # status, result and the saved row change together: nobody sees "done" in memory
            m["result"], m["status"] = result, final        # while the database (and a restart) still says "running"
            m.pop("_finishing", None)
            self._persist(m)
        self.bus.publish("mission_done", id=m["id"], status=m["status"], goal=short(m["goal"], 80))
        if self.notifier:
            self.notifier.send("Mission finished", f"{short(m['goal'], 60)}: {m['status']}", "normal")

    def _merge(self, m: dict) -> str:
        sections = []
        for i, p in enumerate(m["parts"], 1):
            mark = {"done": "", "failed": " (FAILED)", "running": " (unfinished)"}.get(p["status"], "")
            owner = f" [{p['role_name']}]" if p.get("role_name") else ""
            sections.append(f"[{i}]{owner} {short(p['prompt'], 90)}{mark}\n{p['result'].strip() or '(no result)'}")
        body = "\n\n".join(sections)
        if len(m["parts"]) > 1 and sum(len(p["result"]) for p in m["parts"]) > 400:
            try:
                comp = self.router.complete(
                    [{"role": "user", "content": f"Goal: {m['goal']}\n\nResults from parallel workers:\n{body[:9000]}\n\n"
                                                 "Write one clear combined answer to the goal. Note anything that failed or conflicts."}],
                    "You merge results from several workers into one honest answer. No markdown.", hint="normal", max_tokens=900)
                if comp.backend != "offline" and comp.text.strip():
                    return comp.text.strip() + "\n\n--- details ---\n" + body
            except Exception:  # noqa: BLE001
                pass
        return body

    # ---- views / control
    def get(self, mid: int) -> dict | None:
        m = self.live.get(int(mid))
        if m:
            for p in m["parts"]:
                self._sync(p)
            return m
        row = self.db.one("SELECT * FROM missions WHERE id=?", (int(mid),))
        if not row:
            return None
        return {"id": row["id"], "goal": row["goal"], "status": row["status"], "result": row["result"],
                "parts": self._decode_parts(row["parts"], row["status"])}

    def status_text(self, mid: int | None = None) -> str:
        if mid in (None, ""):
            rows = self.db.query("SELECT id,goal,status FROM missions ORDER BY id DESC LIMIT 8")
            return "\n".join(f"#{r['id']} [{r['status']}] {short(r['goal'], 70)}" for r in rows) or "No missions yet."
        m = self.get(int(mid))
        if not m:
            return f"No mission #{mid}."
        lines = [f"Mission #{m['id']} [{m['status']}]: {short(m['goal'], 100)}"]
        for i, p in enumerate(m["parts"], 1):
            owner = f" <{p['role_name']}>" if p.get("role_name") else ""
            lines.append(f"  {i}. [{p['status']}]{owner} {short(p['prompt'], 80)}")
        if m["status"] != "running" and m.get("result"):
            lines += ["", m["result"]]
        return "\n".join(lines)

    def cancel(self, mid: int) -> str:
        m = self.live.get(int(mid))
        if not m or m["status"] != "running":
            return f"Mission #{mid} isn't running."
        n = sum(1 for p in m["parts"] if p["bid"] and self.bg.cancel(p["bid"]))
        return f"Asked {n} part(s) of mission #{mid} to stop."
