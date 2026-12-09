"""What each AI provider was used for and what it cost: one row per model call (local calls are free and still counted).

Token counts come from the provider's own reply when it sends them ("usage"); otherwise they are estimated from the text
(about 4 characters per token) and marked as estimates. Costs use core/catalog.price (estimates; user overrides win).
The daily cloud budget (brain.cloud_budget_usd_day, 0 = no limit) is enforced by the router before every cloud call."""
from __future__ import annotations

import time

from . import catalog


def est_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)


class Usage:
    def __init__(self, db, cfg, clock=time.time):
        self.db, self.cfg, self.clock = db, cfg, clock
        self.db.script("""CREATE TABLE IF NOT EXISTS ai_usage(
            id INTEGER PRIMARY KEY, ts REAL, day TEXT, provider TEXT, model TEXT, kind TEXT,
            tin INTEGER, tout INTEGER, cost REAL, estimated INTEGER, ok INTEGER);
            CREATE INDEX IF NOT EXISTS ai_usage_day ON ai_usage(day, provider);""")

    def _day(self, ts: float | None = None) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.clock() if ts is None else ts))

    def record(self, provider: str, model: str, kind: str, prompt_chars: int, reply: str, usage: dict | None = None, ok: bool = True) -> dict:
        u = usage or {}
        tin = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        tout = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
        estimated = not (tin and tout)
        if not tin:
            tin = max(1, prompt_chars // 4)
        if not tout:
            tout = est_tokens(reply)
        cost = 0.0
        if kind == "cloud":
            p = catalog.price(self.cfg, provider, model)
            cost = (tin * p[0] + tout * p[1]) / 1_000_000 if p else 0.0
        row = {"provider": provider, "model": model, "tin": tin, "tout": tout, "cost": round(cost, 6), "estimated": estimated}
        self.db.run("INSERT INTO ai_usage(ts, day, provider, model, kind, tin, tout, cost, estimated, ok) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (self.clock(), self._day(), provider, model or "", kind, tin, tout, cost, int(estimated), int(ok)))
        return row

    def spend_today(self) -> float:
        r = self.db.one("SELECT COALESCE(SUM(cost), 0) AS c FROM ai_usage WHERE day=? AND kind='cloud'", (self._day(),))
        return float(r["c"] if r else 0.0)

    def budget(self) -> float:
        try:
            return max(0.0, float(self.cfg.get("brain.cloud_budget_usd_day", 1.0) or 0.0))
        except (TypeError, ValueError):
            return 0.0

    def over_budget(self) -> bool:
        b = self.budget()
        return b > 0 and self.spend_today() >= b

    def today(self) -> list[dict]:
        rows = self.db.query("""SELECT provider, model, kind, COUNT(*) AS calls, SUM(tin) AS tin, SUM(tout) AS tout,
                                SUM(cost) AS cost, MAX(estimated) AS estimated FROM ai_usage WHERE day=?
                                GROUP BY provider, model ORDER BY cost DESC, calls DESC""", (self._day(),))
        out = []
        for r in rows:
            d = dict(r)
            d["priced"] = d["kind"] != "cloud" or catalog.price(self.cfg, d["provider"], d["model"]) is not None
            out.append(d)
        return out
