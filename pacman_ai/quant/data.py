"""Validated, provenance-aware market-data primitives.

No network provider is selected here. Provider adapters can later construct
these objects, while the validation boundary stays deterministic and testable.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math


class DataQualityError(ValueError):
    """Raised when market data is malformed, unordered, or too old to use."""


@dataclass(frozen=True)
class OHLCVBar:
    """One OHLCV candle. Timestamps must be timezone-aware."""

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    def __post_init__(self) -> None:
        if not isinstance(self.timestamp, datetime) or self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise DataQualityError("bar timestamp must include a timezone")
        object.__setattr__(self, "timestamp", self.timestamp.astimezone(timezone.utc))
        for field in ("open", "high", "low", "close", "volume"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise DataQualityError(f"{field} must be a finite number")
            object.__setattr__(self, field, float(value))
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise DataQualityError("OHLC prices must be greater than zero")
        if self.volume < 0:
            raise DataQualityError("volume cannot be negative")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close) or self.low > self.high:
            raise DataQualityError("OHLC values are internally inconsistent")


@dataclass(frozen=True)
class MarketDataSnapshot:
    """A set of bars with explicit source and retrieval-time provenance."""

    symbol: str
    source: str
    retrieved_at: datetime
    bars: tuple[OHLCVBar, ...]
    delayed: bool = True

    def __post_init__(self) -> None:
        if not self.symbol or not self.symbol.strip():
            raise DataQualityError("symbol is required")
        if not self.source or not self.source.strip():
            raise DataQualityError("data source is required")
        if not isinstance(self.retrieved_at, datetime) or self.retrieved_at.tzinfo is None or self.retrieved_at.utcoffset() is None:
            raise DataQualityError("retrieved_at must include a timezone")
        object.__setattr__(self, "retrieved_at", self.retrieved_at.astimezone(timezone.utc))
        object.__setattr__(self, "bars", tuple(self.bars))
        if not self.bars:
            raise DataQualityError("snapshot must contain at least one bar")
        if not all(isinstance(bar, OHLCVBar) for bar in self.bars):
            raise DataQualityError("snapshot bars must be OHLCVBar values")
        previous = None
        for bar in self.bars:
            if previous is not None and bar.timestamp <= previous:
                raise DataQualityError("bar timestamps must be strictly increasing")
            if bar.timestamp > self.retrieved_at:
                raise DataQualityError("bar timestamp cannot be after the retrieval timestamp")
            previous = bar.timestamp
        if not isinstance(self.delayed, bool):
            raise DataQualityError("delayed must be an explicit boolean")


def validate_snapshot(
    snapshot: MarketDataSnapshot,
    *,
    now: datetime,
    max_age_seconds: float,
) -> MarketDataSnapshot:
    """Reject future retrieval times and snapshots older than the caller's freshness limit."""
    if not isinstance(snapshot, MarketDataSnapshot):
        raise DataQualityError("expected a MarketDataSnapshot")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise DataQualityError("now must include a timezone")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, (int, float)) or not math.isfinite(float(max_age_seconds)) or max_age_seconds < 0:
        raise DataQualityError("max_age_seconds must be a finite non-negative number")
    age = (now.astimezone(timezone.utc) - snapshot.retrieved_at).total_seconds()
    if age < 0:
        raise DataQualityError("snapshot retrieval timestamp is in the future")
    if age > float(max_age_seconds):
        raise DataQualityError(f"market data is stale ({age:.1f}s old; limit {float(max_age_seconds):.1f}s)")
    return snapshot
