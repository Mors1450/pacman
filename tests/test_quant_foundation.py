"""Q0 Quant foundation: deterministic data-quality and metric tests."""
from datetime import datetime, timedelta, timezone
import unittest

from pacman_ai.quant import (
    DataQualityError,
    MarketDataSnapshot,
    OHLCVBar,
    max_drawdown,
    simple_returns,
    validate_snapshot,
    volatility,
)


class QuantMarketData(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
        self.bar = OHLCVBar(
            timestamp=self.now - timedelta(minutes=1),
            open=100,
            high=105,
            low=98,
            close=103,
            volume=1200,
        )
        self.snapshot = MarketDataSnapshot(
            symbol="TEST",
            source="deterministic-fixture",
            retrieved_at=self.now,
            bars=(self.bar,),
            delayed=True,
        )

    def test_valid_snapshot_keeps_provenance_and_delay_label(self):
        result = validate_snapshot(self.snapshot, now=self.now, max_age_seconds=60)
        self.assertEqual(result.symbol, "TEST")
        self.assertEqual(result.source, "deterministic-fixture")
        self.assertTrue(result.delayed)
        self.assertEqual(result.bars[0].timestamp.tzinfo, timezone.utc)

    def test_rejects_naive_timestamps(self):
        with self.assertRaisesRegex(DataQualityError, "timezone"):
            OHLCVBar(datetime(2026, 12, 25, 11, 59), 100, 105, 98, 103, 10)

    def test_rejects_invalid_ohlcv(self):
        with self.assertRaisesRegex(DataQualityError, "inconsistent"):
            OHLCVBar(self.bar.timestamp, 100, 99, 98, 103, 10)
        with self.assertRaisesRegex(DataQualityError, "negative"):
            OHLCVBar(self.bar.timestamp, 100, 105, 98, 103, -1)
        with self.assertRaisesRegex(DataQualityError, "finite"):
            OHLCVBar(self.bar.timestamp, 100, float("nan"), 98, 103, 10)

    def test_rejects_duplicate_or_future_bars(self):
        with self.assertRaisesRegex(DataQualityError, "strictly increasing"):
            MarketDataSnapshot("TEST", "fixture", self.now, (self.bar, self.bar))
        future = OHLCVBar(self.now + timedelta(seconds=1), 100, 105, 98, 103, 10)
        with self.assertRaisesRegex(DataQualityError, "after the retrieval"):
            MarketDataSnapshot("TEST", "fixture", self.now, (future,))

    def test_rejects_missing_provenance_and_empty_data(self):
        with self.assertRaisesRegex(DataQualityError, "source"):
            MarketDataSnapshot("TEST", " ", self.now, (self.bar,))
        with self.assertRaisesRegex(DataQualityError, "at least one"):
            MarketDataSnapshot("TEST", "fixture", self.now, ())

    def test_rejects_stale_or_future_snapshot(self):
        with self.assertRaisesRegex(DataQualityError, "stale"):
            validate_snapshot(self.snapshot, now=self.now + timedelta(seconds=61), max_age_seconds=60)
        with self.assertRaisesRegex(DataQualityError, "future"):
            validate_snapshot(self.snapshot, now=self.now - timedelta(seconds=1), max_age_seconds=60)

    def test_rejects_invalid_freshness_inputs(self):
        with self.assertRaisesRegex(DataQualityError, "non-negative"):
            validate_snapshot(self.snapshot, now=self.now, max_age_seconds=-1)
        with self.assertRaisesRegex(DataQualityError, "timezone"):
            validate_snapshot(self.snapshot, now=datetime(2026, 12, 25), max_age_seconds=60)


class QuantMetrics(unittest.TestCase):
    def test_simple_returns(self):
        self.assertAlmostEqual(simple_returns([100, 110, 99])[0], 0.10)
        self.assertAlmostEqual(simple_returns([100, 110, 99])[1], -0.10)

    def test_max_drawdown(self):
        self.assertAlmostEqual(max_drawdown([100, 120, 90, 110]), 0.25)
        self.assertEqual(max_drawdown([100, 101, 102]), 0)

    def test_volatility_is_deterministic(self):
        self.assertAlmostEqual(volatility([0.01, -0.01, 0.02]), 0.2424871131, places=8)

    def test_rejects_insufficient_or_invalid_metrics(self):
        with self.assertRaises(ValueError):
            simple_returns([])
        with self.assertRaises(ValueError):
            simple_returns([100])
        with self.assertRaises(ValueError):
            max_drawdown([100, 0])
        with self.assertRaises(ValueError):
            max_drawdown([100, True])
        with self.assertRaises(ValueError):
            volatility([0.01])
        with self.assertRaises(ValueError):
            volatility([0.01, float("nan")])


if __name__ == "__main__":
    unittest.main()
