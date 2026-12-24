"""'Help me plan my week' (vision list) without a model: fixed things per day, free days, goals that need time. Real tool with
real reminders + goals stores; calendar events are labelled test data (no calendar link in CI)."""
import datetime as dt
import time

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.core.weekplan import plan_week


class WeekPlan(PMCase):
    def test_days_free_days_due_and_goals(self):
        now = dt.datetime(2026, 12, 21, 9, 0).timestamp()                      # a Monday morning
        day = 86400
        evs = [{"start": now + 2 * 3600, "end": now + 3 * 3600, "summary": "Dentist"},
               {"start": now + day + 3600, "end": now + day + 7200, "summary": "Football"}]
        rem = [{"next_run": now + 2 * day + 3600, "text": "call grandma"}]
        hw = [{"due": now + 3 * day, "title": "Essay", "course": "English"}, {"due": now - day, "title": "Lab report", "course": "Science"}]
        out = plan_week(evs, rem, hw, [{"title": "Learn guitar"}], now)
        self.assertTrue(out.startswith("Overdue: Lab report"))
        self.assertIn("Today:\n  11:00 AM  Dentist", out)
        self.assertIn("Tomorrow:\n  10:00 AM  Football", out)
        self.assertIn("reminder: call grandma", out)
        self.assertIn("DUE  Essay (English)", out)
        self.assertIn("Saturday Dec 26: free", out)
        self.assertIn("Goals that still need time: Learn guitar - your free days: Friday Dec 25", out)

    def test_the_tool_uses_real_reminders_and_goals(self):
        app = self.make_app()
        app.reminders.add("tomorrow at 5pm", "buy a gift")
        app.goals.add("Finish the website")
        out = app.registry.get("calendar.week").fn()
        self.assertIn("reminder: buy a gift", out)
        self.assertIn("Finish the website", out)
        self.assertIn("No calendar connected", out)

    def test_routes(self):
        for q in ("help me plan my week", "plan my week", "what does my week look like"):
            self.assertEqual(offline.intent(q), {"tool": "calendar.week", "args": {}}, q)
