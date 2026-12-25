"""PakMan Quant: deterministic market research primitives.

The initial package is deliberately offline and simulation-only. It does not
connect to brokers, place orders, or move money.
"""

from .data import DataQualityError, MarketDataSnapshot, OHLCVBar, validate_snapshot
from .metrics import max_drawdown, simple_returns, volatility

__all__ = [
    "DataQualityError",
    "MarketDataSnapshot",
    "OHLCVBar",
    "max_drawdown",
    "simple_returns",
    "validate_snapshot",
    "volatility",
]
