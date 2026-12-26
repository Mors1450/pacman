"""Small deterministic long/flat backtest engine for research fixtures.

Signals are known only after a bar closes and are executed at the NEXT bar's
open. This deliberately avoids same-bar close fills and makes the timing
contract explicit. It is an offline simulator, not a broker integration.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math

from .data import OHLCVBar


@dataclass(frozen=True)
class SimulatedFill:
    signal_timestamp: datetime
    timestamp: datetime
    side: str
    quantity: float
    price: float
    fee: float


@dataclass(frozen=True)
class BacktestResult:
    initial_cash: float
    ending_equity: float
    total_return: float
    equity_curve: tuple[float, ...]
    fills: tuple[SimulatedFill, ...]
    data_sha256: str
    fee_bps: float
    slippage_bps: float


def _nonnegative_bps(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or value < 0 or value >= 10_000:
        raise ValueError(f"{name} must be finite and between 0 and 10,000 basis points")
    return float(value)


def run_backtest(
    bars,
    target_weights,
    *,
    initial_cash: float = 10_000.0,
    fee_bps: float = 5.0,
    slippage_bps: float = 5.0,
) -> BacktestResult:
    """Run a single-instrument long/flat backtest using next-bar-open execution.

    A target weight is observed only after its bar closes. It can first affect
    a fill at the next bar open. The final signal is not executed.
    """
    bars = tuple(bars)
    weights = tuple(target_weights)
    if len(bars) < 2 or not all(isinstance(bar, OHLCVBar) for bar in bars):
        raise ValueError("at least two valid OHLCV bars are required")
    if len(weights) != len(bars):
        raise ValueError("one target weight is required for each bar")
    previous = None
    for bar in bars:
        if previous is not None and bar.timestamp <= previous:
            raise ValueError("bar timestamps must be strictly increasing")
        previous = bar.timestamp
    parsed_weights = []
    for weight in weights:
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(float(weight)) or not 0 <= weight <= 1:
            raise ValueError("target weights must be finite numbers between 0 and 1")
        parsed_weights.append(float(weight))
    if isinstance(initial_cash, bool) or not isinstance(initial_cash, (int, float)) or not math.isfinite(float(initial_cash)) or initial_cash <= 0:
        raise ValueError("initial_cash must be a finite positive number")
    initial_cash = float(initial_cash)
    fee_bps = _nonnegative_bps(fee_bps, "fee_bps")
    slippage_bps = _nonnegative_bps(slippage_bps, "slippage_bps")

    fee_rate = fee_bps / 10_000.0
    slip_rate = slippage_bps / 10_000.0
    cash, shares = initial_cash, 0.0
    curve = [initial_cash]
    fills: list[SimulatedFill] = []

    for i in range(1, len(bars)):
        bar = bars[i]
        desired_weight = parsed_weights[i - 1]
        open_equity = cash + shares * bar.open
        desired_value = open_equity * desired_weight
        current_value = shares * bar.open
        delta_value = desired_value - current_value
        if abs(delta_value) > 1e-12:
            side = "buy" if delta_value > 0 else "sell"
            fill_price = bar.open * (1.0 + slip_rate if side == "buy" else 1.0 - slip_rate)
            # Buys reserve fees and slippage up front so a 100% target cannot
            # borrow cash. Sells are capped at the held share count (no shorts).
            if side == "buy":
                quantity = delta_value / (fill_price * (1.0 + fee_rate))
            else:
                quantity = min(shares, abs(delta_value) / bar.open)
            notional = quantity * fill_price
            fee = notional * fee_rate
            signed_quantity = quantity if side == "buy" else -quantity
            cash -= signed_quantity * fill_price + fee
            shares += signed_quantity
            fills.append(SimulatedFill(
                signal_timestamp=bars[i - 1].timestamp,
                timestamp=bar.timestamp,
                side=side,
                quantity=quantity,
                price=fill_price,
                fee=fee,
            ))
        curve.append(cash + shares * bar.close)

    ending_equity = curve[-1]
    payload = [[bar.timestamp.isoformat(), bar.open, bar.high, bar.low, bar.close, bar.volume] for bar in bars]
    digest = hashlib.sha256(json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return BacktestResult(
        initial_cash=initial_cash,
        ending_equity=ending_equity,
        total_return=ending_equity / initial_cash - 1.0,
        equity_curve=tuple(curve),
        fills=tuple(fills),
        data_sha256=digest,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
