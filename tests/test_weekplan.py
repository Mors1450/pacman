"""'Help me plan my week' (vision list) without a model: fixed things per day, free days, goals that need time. Real tool with
real reminders + goals stores; calendar events are labelled test data (no calendar link in CI)."""
import datetime as dt
import time
from pathlib import Path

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


class StudyPlan(PMCase):
    """Blueprint 374: study sessions in free time before deadlines. Calendar events and homework are labelled test data."""
    def test_sessions_avoid_events_deadlines_and_the_past(self):
        from pacman_ai.core.weekplan import study_slots
        now = dt.datetime(2026, 12, 21, 17, 10).timestamp()                       # Monday 5:10 pm
        mon = dt.datetime(2026, 12, 21)
        evs = [{"start": mon.replace(hour=17, minute=30).timestamp(), "end": mon.replace(hour=19).timestamp(), "summary": "Football"}]
        hw = [{"due": (mon + dt.timedelta(days=2)).replace(hour=9).timestamp(), "title": "Essay", "course": "English"},
              {"due": (mon + dt.timedelta(days=1)).replace(hour=8).timestamp(), "title": "Maths sheet"}]
        sessions, problems = study_slots(hw, evs, now, 7, ("16:00", "21:00"), 45)
        starts = [(dt.datetime.fromtimestamp(s["start"]).strftime("%a %H:%M"), s["title"]) for s in sessions]
        self.assertEqual(starts[0], ("Mon 19:00", "Maths sheet"))                 # after football, earliest deadline first
        self.assertIn(("Mon 19:45", "Essay (English)"), starts)
        self.assertIn(("Tue 16:00", "Essay (English)"), starts)
        self.assertEqual(problems, ["Maths sheet: only 1 of 2 sessions fit in your free time before it's due"])
        for s in sessions:
            self.assertGreaterEqual(s["start"], now)
            self.assertFalse(any(s["start"] < e["end"] and s["end"] > e["start"] for e in evs))

    def test_tool_suggests_then_adds_reminders_only_when_asked(self):
        app = self.make_app()
        if getattr(app, "school", None) is None:
            self.skipTest("no homework store")
        due = time.time() + 3 * 86400
        app.db.run("INSERT INTO homework(course,title,due,status) VALUES (?,?,?,?)", ("Science", "Lab report", due, "open"))
        before = len([r for r in app.scheduler.list() if r["kind"] == "reminder"])
        out = app.registry.get("study.plan").fn()
        self.assertIn("Lab report (Science)", out)
        self.assertIn("Nothing was added", out)
        self.assertEqual(len([r for r in app.scheduler.list() if r["kind"] == "reminder"]), before)
        out = app.registry.get("study.plan").fn(remind="true")
        added = [r for r in app.scheduler.list() if r["kind"] == "reminder"]
        self.assertEqual(len(added), before + 2)
        self.assertIn("Added 2 reminder(s)", out)
        self.assertTrue(all(r["payload"]["text"].startswith("Study: Lab report") for r in added[-2:]))

    def test_routes(self):
        self.assertEqual(offline.intent("make me a study plan"), {"tool": "study.plan", "args": {}})
        self.assertEqual(offline.intent("when should i study"), {"tool": "study.plan", "args": {}})
        self.assertEqual(offline.intent("add the study plan as reminders"), {"tool": "study.plan", "args": {"remind": "true"}})


class FreeCheck(PMCase):
    """Blueprint 335 (conflicts): calendar events are labelled test data."""
    def test_free_busy_and_the_nearest_slot(self):
        from pacman_ai.core.weekplan import _duration, free_check
        day = dt.datetime(2026, 12, 22)
        evs = [{"start": day.replace(hour=15).timestamp(), "end": day.replace(hour=16).timestamp(), "summary": "Dentist"},
               {"start": day.replace(hour=16).timestamp(), "end": day.replace(hour=17).timestamp(), "summary": "Call"}]
        self.assertIn("You're free", free_check(evs, day.replace(hour=11).timestamp(), 60))
        out = free_check(evs, day.replace(hour=15, minute=30).timestamp(), 60)
        self.assertIn("Not free", out)
        self.assertIn("Dentist (3:00 PM-4:00 PM)", out)
        self.assertIn("Call (4:00 PM-5:00 PM)", out)
        self.assertIn("Nearest free 60 minutes that day: 2:00 PM", out)          # 2:00-3:00 (2:30 would overlap the dentist)
        self.assertEqual((_duration("for an hour"), _duration("for 30 minutes"), _duration("2 hours"), _duration("")), (60, 30, 120, 60))

    def test_routes_need_a_time(self):
        self.assertEqual(offline.intent("am i free tomorrow at 3pm"), {"tool": "calendar.free", "args": {"when": "tomorrow at 3pm"}})
        self.assertEqual(offline.intent("do i have anything on friday at 10am"), {"tool": "calendar.free", "args": {"when": "friday at 10am"}})
        self.assertNotEqual((offline.intent("am i free") or {}).get("tool"), "calendar.free")

    def test_without_a_calendar_it_says_so(self):
        app = self.make_app()
        self.assertIn("No calendar is connected", app.registry.get("calendar.free").fn("tomorrow at 3pm"))


class MeetingPrep(PMCase):
    """Blueprint 340: a real .ics file through the real calendar parser; the meeting and the memory are labelled test data."""
    def test_next_meeting_with_people_agenda_and_memory(self):
        app = self.make_app()
        start = time.time() + 3 * 3600
        stamp = lambda t: time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t))   # noqa: E731
        ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:m1\nDTSTART:" + stamp(start) + "\nDTEND:" + stamp(start + 3600) +
               "\nSUMMARY:Robotics club budget\nLOCATION:Room 12\nDESCRIPTION:1. Parts order\\n2. Competition fees\n"
               "ORGANIZER;CN=Ms Patel:mailto:patel@school.example\nATTENDEE;CN=Sam:mailto:sam@example.com\n"
               "ATTENDEE:mailto:alex@example.com\nEND:VEVENT\nEND:VCALENDAR\n")
        path = Path(self.home) / "club.ics"
        path.write_text(ics, encoding="utf-8")
        app.calendar.add_source("club", str(path))
        app.memory.add("The robotics club budget is 400 pounds this term", kind="fact")
        out = app.registry.get("meeting.prep").fn()
        self.assertIn("Robotics club budget @ Room 12", out.splitlines()[0])
        self.assertIn("People: Ms Patel (organiser), Sam, alex", out)
        self.assertIn("Agenda: 1. Parts order 2. Competition fees", out)
        self.assertIn("400 pounds", out)
        self.assertIn("No upcoming meeting matching 'dentist'", app.registry.get("meeting.prep").fn("dentist"))

    def test_routes(self):
        self.assertEqual(offline.intent("prepare me for my next meeting"), {"tool": "meeting.prep", "args": {"name": ""}})
        self.assertEqual(offline.intent("get me ready for the robotics meeting"), {"tool": "meeting.prep", "args": {"name": "robotics"}})
        self.assertEqual(offline.intent("prep for my call with sam"), {"tool": "meeting.prep", "args": {"name": "sam"}})
