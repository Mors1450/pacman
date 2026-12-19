"""What each AI provider was used for and what it cost: one row per model call (local calls are free and still counted).

Token counts come from the provider's own reply when it sends them ("usage", including streamed replies); otherwise they are
estimated from the text (about 4 characters per token) and marked as estimates. Costs use core/catalog.price (estimates; user
overrides win). A cloud model with NO known price is never treated as free: it is charged at brain.unpriced_usd_per_mtok and
marked "unpriced", so the budgets still stop spending.

Limits (all enforced by the router before every cloud call; 0 = no limit):
  brain.cloud_budget_usd_day    daily spend
  brain.cloud_budget_usd_month  calendar-month spend
A call is also refused when the cost of its prompt alone would cross a limit (the reply's cost can't be known in advance)."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

from . import catalog

DEFAULT_UNPRICED = (5.0, 25.0)       # USD per 1M tokens: deliberately high so an unknown model can't quietly blow the budget


_ATTR = threading.local()


@contextmanager
def attributed(tag: str):
    """Tag the AI calls made on THIS thread (e.g. 'software_engineer|12' = that agent, mission 12), so the Agent Control
    Center can show what each agent's work cost. Bookkeeping only: it never changes routing, budgets or privacy."""
    prev = getattr(_ATTR, "tag", "")
    _ATTR.tag = str(tag or "")[:80]
    try:
        yield
    finally:
        _ATTR.tag = prev


def current_tag() -> str:
    return getattr(_ATTR, "tag", "")


def est_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)


class Usage:
    def __init__(self, db, cfg, clock=time.time):
        self.db, self.cfg, self.clock = db, cfg, clock
        self.db.script("""CREATE TABLE IF NOT EXISTS ai_usage(
            id INTEGER PRIMARY KEY, ts REAL, day TEXT, provider TEXT, model TEXT, kind TEXT,
            tin INTEGER, tout INTEGER, cost REAL, estimated INTEGER, ok INTEGER);
            CREATE INDEX IF NOT EXISTS ai_usage_day ON ai_usage(day, provider);""")
        for col in ("priced INTEGER DEFAULT 1", "agent TEXT DEFAULT ''"):   # older databases: add columns in place, keep every row
            try:
                self.db.script(f"ALTER TABLE ai_usage ADD COLUMN {col};")
            except Exception:  # noqa: BLE001 - already there
                pass

    def _day(self, ts: float | None = None) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.clock() if ts is None else ts))

    def unpriced_rate(self) -> tuple[float, float]:
        v = self.cfg.get("brain.unpriced_usd_per_mtok", list(DEFAULT_UNPRICED))
        try:
            return float(v[0]), float(v[1])
        except (TypeError, ValueError, IndexError):
            return DEFAULT_UNPRICED

    def rate(self, provider: str, model: str) -> tuple[tuple[float, float], bool]:
        """((USD per 1M in, USD per 1M out), priced?) - unknown prices fall back to the conservative unpriced rate."""
        p = catalog.price(self.cfg, provider, model)
        return (p, True) if p else (self.unpriced_rate(), False)

    def record(self, provider: str, model: str, kind: str, prompt_chars: int, reply: str, usage: dict | None = None, ok: bool = True) -> dict:
        u = usage or {}
        tin = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        tout = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
        estimated = not (tin and tout)
        if not tin:
            tin = max(1, prompt_chars // 4)
        if not tout:
            tout = est_tokens(reply)
        cost, priced = 0.0, True
        if kind == "cloud":
            (pin, pout), priced = self.rate(provider, model)
            cost = (tin * pin + tout * pout) / 1_000_000
        row = {"provider": provider, "model": model, "tin": tin, "tout": tout, "cost": round(cost, 6), "estimated": estimated,
               "priced": priced}
        self.db.run("INSERT INTO ai_usage(ts, day, provider, model, kind, tin, tout, cost, estimated, ok, priced, agent) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (self.clock(), self._day(), provider, model or "", kind, tin, tout, cost, int(estimated), int(ok), int(priced),
                     current_tag()))
        return row

    # ---------------------------------------------------------------- limits
    def spend_today(self) -> float:
        r = self.db.one("SELECT COALESCE(SUM(cost), 0) AS c FROM ai_usage WHERE day=? AND kind='cloud'", (self._day(),))
        return float(r["c"] if r else 0.0)

    def spend_month(self) -> float:
        r = self.db.one("SELECT COALESCE(SUM(cost), 0) AS c FROM ai_usage WHERE substr(day, 1, 7)=? AND kind='cloud'",
                        (self._day()[:7],))
        return float(r["c"] if r else 0.0)

    def _limit(self, key: str, default: float) -> float:
        try:
            return max(0.0, float(self.cfg.get(key, default) or 0.0))
        except (TypeError, ValueError):
            return 0.0

    def budget(self) -> float:
        return self._limit("brain.cloud_budget_usd_day", 1.0)

    def budget_month(self) -> float:
        return self._limit("brain.cloud_budget_usd_month", 0.0)

    def over_budget(self) -> bool:
        b, m = self.budget(), self.budget_month()
        return (b > 0 and self.spend_today() >= b) or (m > 0 and self.spend_month() >= m)

    def check(self, provider: str, model: str, prompt_chars: int) -> str:
        """'' when this cloud call is within every limit, else the reason it is refused (shown to the user, never silent)."""
        b, m = self.budget(), self.budget_month()
        if not b and not m:
            return ""
        (pin, _), priced = self.rate(provider, model)
        prompt_cost = max(1, prompt_chars // 4) * pin / 1_000_000
        day, month = self.spend_today(), self.spend_month()
        if b and day + prompt_cost > b:
            return f"daily cloud budget reached (${day:.4f} of ${b:.2f} spent today)"
        if m and month + prompt_cost > m:
            return f"monthly cloud budget reached (${month:.4f} of ${m:.2f} spent this month)"
        return ""

    # ---------------------------------------------------------------- reports
    def today(self) -> list[dict]:
        rows = self.db.query("""SELECT provider, model, kind, COUNT(*) AS calls, SUM(tin) AS tin, SUM(tout) AS tout,
                                SUM(cost) AS cost, MAX(estimated) AS estimated, MIN(COALESCE(priced, 1)) AS priced_all
                                FROM ai_usage WHERE day=? GROUP BY provider, model ORDER BY cost DESC, calls DESC""", (self._day(),))
        out = []
        for r in rows:
            d = dict(r)
            d["priced"] = d["kind"] != "cloud" or bool(d.pop("priced_all", 1))
            out.append(d)
        return out

    def month(self) -> list[dict]:
        """This calendar month per provider: calls, tokens (real vs estimated), cost, failures."""
        rows = self.db.query("""SELECT provider, kind, COUNT(*) AS calls, SUM(tin) AS tin, SUM(tout) AS tout, SUM(cost) AS cost,
                                SUM(estimated) AS estimated_calls, SUM(1 - ok) AS failed FROM ai_usage WHERE substr(day, 1, 7)=?
                                GROUP BY provider ORDER BY cost DESC, calls DESC""", (self._day()[:7],))
        return [dict(r) for r in rows]
