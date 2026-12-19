"""Evening summary (blueprint 559) from Pakman's own records: done, needs you, tomorrow; empty sections left out."""
import datetime as dt
import time

from base import PMCase

from pacman_ai.core import evening


class Evening(PMCase):
    def test_quiet_day(self):
        app = self.make_app()
        said, shown = evening.build(app)
        self.assertIn("A quiet day", shown)
        self.assertTrue(said.startswith("Here's your evening wrap-up"))

    def test_done_waiting_and_tomorrow(self):
        app = self.make_app()
        now = time.time()
        app.db.run("INSERT INTO op_missions(objective,constraints,specialist,status,created,updated,budget,scope) VALUES(?,?,?,?,?,?,?,?)",
                   ("Tidy the Downloads folder", "{}", "windows_operator", "completed", now, now, "{}", "{}"))
        app.db.run("INSERT INTO op_missions(objective,constraints,specialist,status,created,updated,budget,scope) VALUES(?,?,?,?,?,?,?,?)",
                   ("Email the client the invoice", "{}", "mission_director", "awaiting_approval", now, now, "{}", "{}"))
        app.db.run("INSERT INTO background_jobs(prompt,source,status,created,ended) VALUES(?,?,?,?,?)", ("research laptops", "user", "done", now, now))
        tomorrow_9 = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time(9, 0)).timestamp()
        app.scheduler.add("dentist", "reminder", f"at:{tomorrow_9}", {"text": "Dentist at 10"})
        said, shown = evening.build(app, now)
        self.assertIn("Done today:\n  - Tidy the Downloads folder\n  - research laptops", shown)
        self.assertIn("Email the client the invoice (awaiting approval)", shown)
        self.assertIn("Today I finished 2 jobs", said)
        self.assertIn("Tomorrow:\n  09:00 Dentist at 10", shown)
        self.assertIn("first is Dentist at 10", said)


class WhyNudge(PMCase):
    def test_explains_the_last_suggestion(self):
        app = self.make_app()
        self.assertIn("haven't brought anything up", app.nudges.why())
        app.nudges.sent("disk")
        out = app.nudges.why("Your disk is 93% full.")
        self.assertIn('I said "Your disk is 93% full."', out)
        self.assertIn("more than 90% full", out)
        self.assertIn("stop reminding me about that", out)
        from pacman_ai.core import offline
        self.assertEqual(offline.intent("why did you tell me that")["tool"], "nudges.why")
