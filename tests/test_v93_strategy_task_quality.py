"""Provider ranking learns from final task success, not noisy tool-call success."""
import unittest

from pacman_ai.db import Database
from pacman_ai.intel.strategy import StrategyOptimizer


class StrategyTaskQualityTests(unittest.TestCase):
    def test_whole_task_outcomes_override_noisy_tool_call_feedback(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        strategy = StrategyOptimizer(db)
        for _ in range(30):
            strategy.record_arm("hard", "provider_a", True, 0.2)
            strategy.record_arm("hard", "provider_b", False, 0.5)
        for _ in range(8):
            strategy.record_task_arm("hard", "provider_a", False, 10.0)
            strategy.record_task_arm("hard", "provider_b", True, 5.0)
        self.assertEqual(strategy.rank("hard", ["provider_a", "provider_b"]), ["provider_b", "provider_a"])
        stats = {row["arm"]: row for row in strategy.arm_stats()}
        self.assertEqual({a: r["rate"] for a, r in stats.items()}, {"provider_a": 0.0, "provider_b": 1.0})     # honest raw outcome
        self.assertEqual({a: r["score"] for a, r in stats.items()}, {"provider_a": 0.1, "provider_b": 0.9})   # smoothed, as ranked

    def test_offline_provider_is_not_learned_as_a_model_arm(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        strategy = StrategyOptimizer(db)
        strategy.record_task_arm("simple", "offline", False, 0.1)
        strategy.record_task_arm("simple", "ollama", True, 1.2)
        self.assertEqual(db.one("SELECT COUNT(*) AS n FROM task_arm_stats")["n"], 1)

    def test_task_outcomes_are_counted_once_and_offline_is_excluded(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        strategy = StrategyOptimizer(db)
        strategy.record_task_arm("simple", "ollama", True, 1.2)
        strategy.record_task_arm("simple", "offline", False, 0.1)
        row = db.one("SELECT * FROM task_arm_stats WHERE ctx='simple' AND arm='ollama'")
        self.assertEqual(row["n"], 1)
        self.assertEqual(db.one("SELECT COUNT(*) AS n FROM task_arm_stats")["n"], 1)
