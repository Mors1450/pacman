"""Small deterministic market metrics; no model-generated calculations."""
from __future__ import annotations

import math
import statistics


def _prices(values, name: str) -> list[float]:
    try:
        raw = list(values)
        if any(isinstance(value, bool) for value in raw):
            raise ValueError
        result = [float(value) for value in raw]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain numeric values") from exc
    if not result or any(not math.isfinite(value) or value <= 0 for value in result):
        raise ValueError(f"{name} must contain finite positive values")
    return result


def simple_returns(closes) -> list[float]:
    """Return close-to-close fractional returns, e.g. 0.02 means +2%."""
    prices = _prices(closes, "closes")
    if len(prices) < 2:
        raise ValueError("at least two closing prices are required")
    return [(current / previous) - 1.0 for previous, current in zip(prices, prices[1:])]


def max_drawdown(equity_curve) -> float:
    """Largest peak-to-trough loss as a positive fraction between 0 and 1."""
    values = _prices(equity_curve, "equity_curve")
    peak = values[0]
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, (peak - value) / peak)
    return worst


def volatility(returns, *, periods_per_year: int = 252) -> float:
    """Annualised sample volatility from periodic fractional returns."""
    try:
        raw = list(returns)
        if any(isinstance(value, bool) for value in raw):
            raise ValueError
        values = [float(value) for value in raw]
    except (TypeError, ValueError) as exc:
        raise ValueError("returns must contain numeric values") from exc
    if len(values) < 2:
        raise ValueError("at least two returns are required")
    if any(not math.isfinite(value) for value in values):
        raise ValueError("returns must be finite")
    if isinstance(periods_per_year, bool) or not isinstance(periods_per_year, int) or periods_per_year <= 0:
        raise ValueError("periods_per_year must be a positive integer")
    return statistics.stdev(values) * math.sqrt(periods_per_year)
