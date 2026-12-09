"""Provider routing must learn from final task outcomes, not only tool-call success."""
import unittest

from pacman_ai.db import Database
from pacman_ai.intel.strategy import StrategyOptimizer


class StrategyTaskQualityTests(unittest.TestCase):
    def test_whole_task_outcomes_override_noisy_tool_call_feedback(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        strategy = StrategyOptimizer(db)
        # The weaker provider has many successful tool calls but repeatedly fails complete tasks.
        for _ in range(30):
            strategy.record_arm("hard", "provider_a", True, 0.2)
            strategy.record_arm("hard", "provider_b", False, 0.5)
        for _ in range(8):
            strategy.record_task_arm("hard", "provider_a", False, 10.0)
            strategy.record_task_arm("hard", "provider_b", True, 5.0)
        ranked = strategy.rank("hard", ["provider_a", "provider_b"])
        self.assertEqual(ranked[0], "provider_b")
        stats = strategy.arm_stats()
        self.assertEqual({r["arm"]: r["rate"] for r in stats},
                         {"provider_a": 0.0, "provider_b": 1.0})

    def test_task_outcomes_are_counted_once_and_offline_is_excluded(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        strategy = StrategyOptimizer(db)
        strategy.record_task_arm("simple", "ollama", True, 1.2)
        strategy.record_task_arm("simple", "offline", False, 0.1)
        row = db.one("SELECT * FROM task_arm_stats WHERE ctx='simple' AND arm='ollama'")
        self.assertEqual(row["n"], 1)
        self.assertEqual(db.one("SELECT COUNT(*) AS n FROM task_arm_stats")["n"], 1)
