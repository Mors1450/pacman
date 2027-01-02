"""PakMan Quant: deterministic market research and offline simulation primitives.

The initial package is deliberately offline and simulation-only. It does not
connect to brokers, place orders, or move money.
"""

from .backtest import BacktestResult, SimulatedFill, run_backtest
from .data import DataQualityError, MarketDataSnapshot, OHLCVBar, validate_snapshot
from .metrics import max_drawdown, simple_returns, volatility

__all__ = [
    "BacktestResult",
    "DataQualityError",
    "MarketDataSnapshot",
    "OHLCVBar",
    "SimulatedFill",
    "max_drawdown",
    "run_backtest",
    "simple_returns",
    "validate_snapshot",
    "volatility",
]
