"""Strategy optimization: Pakman measures what works. It keeps success rate and latency per tool and per
(task-complexity, model) pair, then uses a UCB-style score so the router drifts toward the models and
approaches that actually succeed - while still exploring occasionally."""
from __future__ import annotations

import math
import time


class StrategyOptimizer:
    def __init__(self, db):
        self.db = db
        db.script("""
        CREATE TABLE IF NOT EXISTS arm_stats(ctx TEXT, arm TEXT, n INTEGER DEFAULT 0, ok INTEGER DEFAULT 0,
                                             secs REAL DEFAULT 0, PRIMARY KEY(ctx, arm));
        CREATE TABLE IF NOT EXISTS tool_stats(tool TEXT PRIMARY KEY, n INTEGER DEFAULT 0, ok INTEGER DEFAULT 0, secs REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS usage(day TEXT, arm TEXT, calls INTEGER DEFAULT 0, PRIMARY KEY(day, arm));
        CREATE TABLE IF NOT EXISTS task_arm_stats(ctx TEXT, arm TEXT, n INTEGER DEFAULT 0, ok INTEGER DEFAULT 0,
                                                  secs REAL DEFAULT 0, PRIMARY KEY(ctx, arm));
        """)

    # ---- recording
    def record_arm(self, ctx: str, arm: str, ok: bool, secs: float) -> None:
        self.db.run("INSERT INTO arm_stats(ctx,arm,n,ok,secs) VALUES (?,?,1,?,?) "
                    "ON CONFLICT(ctx,arm) DO UPDATE SET n=n+1, ok=ok+excluded.ok, secs=secs+excluded.secs",
                    (ctx, arm, int(ok), secs))

    def record_task_arm(self, ctx: str, arm: str, ok: bool, secs: float) -> None:
        """Record one final user-task outcome per selected provider, separately from tool-call feedback."""
        if not arm or arm == "offline":
            return
        self.db.run("INSERT INTO task_arm_stats(ctx,arm,n,ok,secs) VALUES (?,?,1,?,?) "
                    "ON CONFLICT(ctx,arm) DO UPDATE SET n=n+1, ok=ok+excluded.ok, secs=secs+excluded.secs",
                    (str(ctx)[:32], str(arm)[:80], int(bool(ok)), max(0.0, float(secs))))

    def record_tool(self, tool: str, ok: bool, secs: float) -> None:
        self.db.run("INSERT INTO tool_stats(tool,n,ok,secs) VALUES (?,1,?,?) "
                    "ON CONFLICT(tool) DO UPDATE SET n=n+1, ok=ok+excluded.ok, secs=secs+excluded.secs",
                    (tool, int(ok), secs))

    def count_call(self, arm: str) -> None:
        day = time.strftime("%Y-%m-%d")
        self.db.run("INSERT INTO usage(day,arm,calls) VALUES (?,?,1) ON CONFLICT(day,arm) DO UPDATE SET calls=calls+1",
                    (day, arm))

    def calls_today(self, arm_prefix: str = "") -> int:
        row = self.db.one("SELECT COALESCE(SUM(calls),0) AS c FROM usage WHERE day=? AND arm LIKE ?",
                          (time.strftime("%Y-%m-%d"), arm_prefix + "%"))
        return int(row["c"])

    # ---- decisions
    def rank(self, ctx: str, arms: list[str], priors: dict[str, float] | None = None) -> list[str]:
        priors = priors or {}
        rows = {r["arm"]: r for r in self.db.query("SELECT * FROM arm_stats WHERE ctx=?", (ctx,))}
        task_rows = {r["arm"]: r for r in self.db.query("SELECT * FROM task_arm_stats WHERE ctx=?", (ctx,))}
        use_task_outcomes = bool(task_rows)
        total = sum(r["n"] for r in task_rows.values()) if use_task_outcomes else sum(r["n"] for r in rows.values())
        scored = []
        for a in arms:
            # Once whole-task outcomes exist, every provider is compared on that same signal.
            r = task_rows.get(a, {"n": 0, "ok": 0}) if use_task_outcomes else rows.get(a, {"n": 0, "ok": 0})
            rate = (r["ok"] + 1) / (r["n"] + 2)                      # Laplace-smoothed success rate
            explore = 0.25 * math.sqrt(math.log(total + 1) / (r["n"] + 1))
            scored.append((priors.get(a, 0.0) + rate - 0.5 + explore, a))
        scored.sort(key=lambda x: -x[0])
        return [a for _, a in scored]

    # ---- reporting
    def tool_stats(self, min_n: int = 1) -> list[dict]:
        rows = self.db.query("SELECT * FROM tool_stats WHERE n>=? ORDER BY n DESC", (min_n,))
        for r in rows:
            r["rate"] = r["ok"] / r["n"]
            r["avg"] = r["secs"] / r["n"]
        return rows

    def arm_stats(self) -> list[dict]:
        rows = self.db.query("SELECT * FROM task_arm_stats ORDER BY ctx, n DESC")
        if not rows:
            rows = self.db.query("SELECT * FROM arm_stats ORDER BY ctx, n DESC")
        for r in rows:
            r["rate"] = r["ok"] / r["n"] if r["n"] else 0            # what really happened (shown to the user)
            r["score"] = (r["ok"] + 1) / (r["n"] + 2)               # the Laplace-smoothed rate the ranking uses
            r["avg"] = r["secs"] / r["n"] if r["n"] else 0
        return rows

    def suggestions(self) -> list[str]:
        out = []
        for r in self.tool_stats(min_n=5):
            if r["rate"] < 0.5:
                out.append(f"Tool '{r['tool']}' fails {100 - r['rate'] * 100:.0f}% of the time ({r['n']} calls) - check its setup or add a fallback.")
            if r["avg"] > 20:
                out.append(f"Tool '{r['tool']}' is slow (avg {r['avg']:.0f}s) - consider running it as a background task.")
        for r in self.arm_stats():
            if r["n"] >= 5 and r["rate"] < 0.6:
                out.append(f"Model '{r['arm']}' struggles with '{r['ctx']}' tasks ({r['rate'] * 100:.0f}% success) - the router is shifting away from it.")
        return out

    def report(self) -> str:
        lines = ["STRATEGY REPORT", "", "Models (by task complexity):"]
        arms = self.arm_stats()
        lines += [f"  {r['ctx']:7} {r['arm']:15} n={r['n']:<4} success={r['rate'] * 100:5.1f}%  avg={r['avg']:.1f}s" for r in arms] or ["  (no data yet)"]
        lines += ["", "Tools:"]
        tools = self.tool_stats()[:15]
        lines += [f"  {r['tool']:22} n={r['n']:<4} success={r['rate'] * 100:5.1f}%  avg={r['avg']:.2f}s" for r in tools] or ["  (no data yet)"]
        sug = self.suggestions()
        if sug:
            lines += ["", "Suggestions:"] + [f"  - {s}" for s in sug]
        return "\n".join(lines)
