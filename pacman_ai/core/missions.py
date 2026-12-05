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
        self._lock = threading.Lock()
        self.live: dict[int, dict] = {}
        db.script("""CREATE TABLE IF NOT EXISTS missions(id INTEGER PRIMARY KEY, goal TEXT, status TEXT, result TEXT, parts TEXT, ts REAL);""")
        bus.subscribe(self._on_event)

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
        mid = self.db.run("INSERT INTO missions(goal,status,result,parts,ts) VALUES (?,?,?,?,?)",
                          (goal[:500], "running", "", json.dumps(parts), time.time()))
        m = {"id": mid, "goal": goal, "parts": [{"prompt": p, "bid": None, "status": "running", "result": ""} for p in parts],
             "status": "running", "result": ""}
        with self._lock:
            self.live[mid] = m
        for part in m["parts"]:
            part["bid"] = self.bg.start(part["prompt"], source="background")
        # a part may have finished before its bid was recorded; reconcile once
        for part in m["parts"]:
            self._sync(part)
        self._check_done(m)
        return {"id": mid, "parts": parts}

    def _sync(self, part: dict) -> None:
        job = self.bg.jobs.get(part["bid"])
        if job and job["status"] != "running":
            part["status"], part["result"] = job["status"], job["result"]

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
                self._check_done(m)

    def _check_done(self, m: dict) -> None:
        with self._lock:
            if m["status"] != "running" or any(p["status"] == "running" or p["bid"] is None for p in m["parts"]):
                return
            ok = sum(1 for p in m["parts"] if p["status"] == "done")
            m["status"] = "done" if ok == len(m["parts"]) else ("failed" if ok == 0 else "partial")
        m["result"] = self._merge(m)
        self.db.run("UPDATE missions SET status=?, result=? WHERE id=?", (m["status"], m["result"][:20000], m["id"]))
        self.bus.publish("mission_done", id=m["id"], status=m["status"], goal=short(m["goal"], 80))
        if self.notifier:
            self.notifier.send("Mission finished", f"{short(m['goal'], 60)}: {m['status']}", "normal")

    def _merge(self, m: dict) -> str:
        sections = []
        for i, p in enumerate(m["parts"], 1):
            mark = {"done": "", "failed": " (FAILED)", "running": " (unfinished)"}.get(p["status"], "")
            sections.append(f"[{i}] {short(p['prompt'], 90)}{mark}\n{p['result'].strip() or '(no result)'}")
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
                "parts": [{"prompt": p, "status": row["status"], "result": "", "bid": None} for p in json.loads(row["parts"] or "[]")]}

    def status_text(self, mid: int | None = None) -> str:
        if mid in (None, ""):
            rows = self.db.query("SELECT id,goal,status FROM missions ORDER BY id DESC LIMIT 8")
            return "\n".join(f"#{r['id']} [{r['status']}] {short(r['goal'], 70)}" for r in rows) or "No missions yet."
        m = self.get(int(mid))
        if not m:
            return f"No mission #{mid}."
        lines = [f"Mission #{m['id']} [{m['status']}]: {short(m['goal'], 100)}"]
        for i, p in enumerate(m["parts"], 1):
            lines.append(f"  {i}. [{p['status']}] {short(p['prompt'], 80)}")
        if m["status"] != "running" and m.get("result"):
            lines += ["", m["result"]]
        return "\n".join(lines)

    def cancel(self, mid: int) -> str:
        m = self.live.get(int(mid))
        if not m or m["status"] != "running":
            return f"Mission #{mid} isn't running."
        n = sum(1 for p in m["parts"] if p["bid"] and self.bg.cancel(p["bid"]))
        return f"Asked {n} part(s) of mission #{mid} to stop."
