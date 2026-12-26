"""Deterministic tests for the offline, long/flat Quant backtest engine."""
from datetime import datetime, timedelta, timezone
import unittest

from pacman_ai.quant.backtest import run_backtest
from pacman_ai.quant.data import OHLCVBar


class QuantBacktest(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 1, 2, 14, 30, tzinfo=timezone.utc)
        self.bars = tuple(
            OHLCVBar(start + timedelta(days=i), price, price, price, price, 1000)
            for i, price in enumerate((100, 110, 121, 100))
        )

    def test_signal_executes_only_at_next_bar_open(self):
        result = run_backtest(self.bars, (1, 1, 0, 0), fee_bps=0, slippage_bps=0)
        self.assertEqual(len(result.fills), 2)
        self.assertEqual(result.fills[0].signal_timestamp, self.bars[0].timestamp)
        self.assertEqual(result.fills[0].timestamp, self.bars[1].timestamp)
        self.assertEqual(result.fills[0].side, "buy")
        self.assertEqual(result.fills[0].price, 110)
        self.assertEqual(result.fills[1].side, "sell")
        self.assertEqual(result.fills[1].timestamp, self.bars[3].timestamp)
        self.assertEqual(result.equity_curve[0], 10_000)

    def test_costs_reduce_equity(self):
        free = run_backtest(self.bars, (1, 1, 0, 0), fee_bps=0, slippage_bps=0)
        costly = run_backtest(self.bars, (1, 1, 0, 0), fee_bps=10, slippage_bps=20)
        self.assertLess(costly.ending_equity, free.ending_equity)
        self.assertGreater(costly.fills[0].fee, 0)

    def test_full_weight_buy_reserves_costs_without_borrowing(self):
        result = run_backtest(self.bars, (1, 0, 0, 0), fee_bps=10, slippage_bps=20)
        first = result.fills[0]
        total_buy_cost = first.quantity * first.price + first.fee
        self.assertLessEqual(total_buy_cost, 10_000.000001)
        self.assertGreaterEqual(result.ending_equity, 0)

    def test_reproducible_data_hash_and_result(self):
        a = run_backtest(self.bars, (1, 0, 0, 0))
        b = run_backtest(self.bars, (1, 0, 0, 0))
        self.assertEqual(a, b)
        self.assertEqual(len(a.data_sha256), 64)

    def test_flat_strategy_has_no_fills(self):
        result = run_backtest(self.bars, (0, 0, 0, 0))
        self.assertEqual(result.fills, ())
        self.assertEqual(result.ending_equity, 10_000)

    def test_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            run_backtest(self.bars[:1], (0,))
        with self.assertRaises(ValueError):
            run_backtest(self.bars, (0, 1))
        with self.assertRaises(ValueError):
            run_backtest(self.bars, (0, 1, 0, 2))
        with self.assertRaises(ValueError):
            run_backtest(self.bars, (0, 1, 0, 0), fee_bps=-1)
        with self.assertRaises(ValueError):
            run_backtest(self.bars, (0, 1, 0, 0), slippage_bps=10_000)
        with self.assertRaises(ValueError):
            run_backtest(self.bars, (0, 1, 0, 0), initial_cash=0)


if __name__ == "__main__":
    unittest.main()
