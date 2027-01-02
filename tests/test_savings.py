"""Savings goals (blueprint 500): tracking only, real ledger store, fixed dates for the monthly amount."""
from datetime import date

from base import PMCase
from pacman_ai.core import offline


class Savings(PMCase):
    def test_set_add_and_monthly_amount(self):
        app = self.make_app()
        m = app.money
        self.assertIn("No savings goals", m.goals_report())
        m.goal_set("new laptop", "800", "2027-06-01")
        m.goal_add("new laptop", "200")
        out = m.goals_report(today=date(2026, 12, 24))
        self.assertIn("new laptop: $200.00 of $800.00 [##--------] 25%", out)
        self.assertIn("$600.00 to go; about $100.00 a month until 2027-06-01", out)
        m.goal_add("new laptop", "700")
        self.assertIn("reached!", m.goals_report())
        with self.assertRaises(LookupError):
            m.goal_add("boat", "5")
        with self.assertRaises(ValueError):
            m.goal_set("x", "0")

    def test_natural_target_dates(self):
        from pacman_ai.intel.money import by_date
        today = date(2026, 12, 24)
        self.assertEqual(by_date("june", today), "2027-06-30")
        self.assertEqual(by_date("june 2028", today), "2028-06-30")
        self.assertEqual(by_date("end of december", today), "2026-12-31")
        self.assertEqual(by_date("2027-03-01", today), "2027-03-01")
        with self.assertRaises(ValueError):
            by_date("someday", today)

    def test_phrases(self):
        self.assertEqual(offline.intent("save 800 for a new laptop by june 2027"),
                         {"tool": "savings.set", "args": {"target": "800", "name": "new laptop", "by": "june 2027"}})
        self.assertEqual(offline.intent("i saved 50 for my new laptop"), {"tool": "savings.add", "args": {"amount": "50", "name": "new laptop"}})
        self.assertEqual(offline.intent("how are my savings goals doing"), {"tool": "savings.list", "args": {}})
