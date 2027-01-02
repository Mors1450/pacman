"""Your lists (intel/lists.py), calendar maths (intel/datecalc.py), the stopwatch, spelling, 'forget my locker code' and
cancelling reminders by words or all at once. Real database in a temp home; no model."""
import datetime as dt
import time
import unittest

from base import PMCase

from pacman_ai.core import director, offline
from pacman_ai.intel import datecalc as D
from pacman_ai.intel import lists as L


class ListsTest(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.t = lambda name, **a: self.app.registry.get(name).fn(**a)

    def test_add_show_cross_off_remove_clear(self):
        out = self.t("lists.add", items="milk, eggs and bread", list="shopping")
        self.assertIn("Added milk, eggs, bread to your shopping list", out)
        self.assertIn("milk was already on it", self.t("lists.add", items="milk", list="grocery"))   # same list, no duplicate
        self.assertIn("Crossed off milk", self.t("lists.done", item="milk"))                         # finds the list it's on
        shown = self.t("lists.show", list="shopping")
        self.assertIn("2 to do", shown)
        self.assertIn("Done: milk", shown)
        self.assertIn("Removed eggs", self.t("lists.remove", item="eggs", list="shopping"))
        self.t("lists.add", items="call the bank", list="to do")
        self.assertIn("to-do (1 to do)", self.t("lists.all"))
        self.assertIn("Cleared 2 items", self.t("lists.clear", list="shopping"))
        self.assertIn("empty", self.t("lists.show", list="shopping"))
        self.assertIn("More than one", (self.t("lists.add", items="green tea, black tea", list="shopping"), self.t("lists.done", item="tea", list="shopping"))[1])

    def test_due_days(self):
        import datetime as _dt
        out = self.t("lists.add", items="pay rent", list="to do", due="tomorrow")
        self.assertIn("due tomorrow", out)
        self.t("lists.add", items="file taxes", list="to do", due="march 3")
        self.t("lists.add", items="no rush", list="to do")
        shown = self.t("lists.show", list="to-do")
        self.assertLess(shown.index("pay rent"), shown.index("file taxes"))        # soonest first, undated last
        self.assertLess(shown.index("file taxes"), shown.index("no rush"))
        self.assertIn("Nothing on your lists is due today", self.t("lists.due", days=0))
        self.assertIn("pay rent (to-do, tomorrow)", self.t("lists.due", days=7))
        self.app.db.run("UPDATE list_items SET due=? WHERE item='pay rent'", ((_dt.date.today() - _dt.timedelta(days=2)).isoformat(),))
        self.assertIn("OVERDUE pay rent", self.t("lists.due", days=0))
        self.assertEqual(offline.intent("add pay rent to my to do list for friday")["args"]["due"], "friday")
        self.assertEqual(offline.intent("what do i have to do today")["tool"], "lists.due")
        friday = D.parse_day("friday", _dt.date(2026, 12, 28))[0]
        self.assertEqual(friday, _dt.date(2027, 1, 1))
        self.assertEqual(D.parse_day("monday", _dt.date(2026, 12, 28))[0], _dt.date(2027, 1, 4))   # 'monday' on a Monday: next week

    def test_risk_and_model_plans_cannot_add(self):
        self.assertEqual(self.app.registry.get("lists.clear").risk({"list": "shopping"})[0], 2)
        self.assertIn("lists.add", director.USER_WORDS_TOOLS)
        self.assertEqual(L.list_name("my To Do list"), "to-do")
        with self.assertRaises(ValueError):
            L.list_name("x" * 60)


class DatesEtc(PMCase):
    def test_until_and_weekday(self):
        t = dt.date(2026, 12, 28)
        self.assertIn("362 days until Christmas (Saturday, December 25, 2027)", D.until("christmas", t))
        self.assertIn("4 days until New Years", D.until("new years", t))
        self.assertIn("Easter (Sunday, March 28, 2027)", D.until("easter", t))
        self.assertIn("Thanksgiving (Thursday, November 25, 2027)", D.until("thanksgiving", t))
        self.assertIn("65 days until March 3", D.until("march 3", t))
        self.assertEqual(D.weekday_of("july 4 2027", t), "July 4, 2027 is a Sunday.")
        with self.assertRaises(ValueError):
            D.until("someday", t)

    def test_stopwatch_spell_and_phrases(self):
        app = self.make_app()
        sw = app.registry.get("clock.stopwatch").fn
        self.assertEqual(sw(action="start"), "Stopwatch started.")
        time.sleep(0.2)
        self.assertIn("Lap 1: 0:00.", sw(action="lap"))
        self.assertIn("Stopped at 0:00.", sw(action="stop"))
        self.assertIn("resumed", sw(action="start"))
        sw(action="reset")
        self.assertIn("isn't running", sw(action="status"))
        self.assertEqual(app.registry.get("text.spell").fn(word="rhythm"), "rhythm: R - H - Y - T - H - M")
        i = offline.intent
        for q, tool in (("how long until christmas", "date.until"), ("what day is july 4 2027", "date.weekday"),
                        ("start a stopwatch", "clock.stopwatch"), ("spell necessary", "text.spell"),
                        ("how many ounces in a pound", "math.convert"), ("add milk and eggs to my shopping list", "lists.add"),
                        ("what's on my to do list", "lists.show"), ("show me my shopping list", "lists.show"),
                        ("cross off milk", "lists.done")):
            self.assertEqual(i(q)["tool"], tool, q)
        self.assertIsNone(i("how many people in the world"))
        self.assertIsNone(i("add this song to my playlist"))


class ForgetAndReminders(PMCase):
    def test_forget_about_and_cancel_reminders(self):
        app = self.make_app()
        app.memory.add("my locker code is 1234", kind="fact")
        app.memory.add("my favourite colour is green", kind="fact")
        out = app.registry.get("memory.forget_about").fn(text="my locker code")
        self.assertIn("Forgot: my locker code is 1234", out)
        self.assertIn("gone", out)
        self.assertFalse(any("locker" in m["text"] for m in app.memory.search("locker code", k=10)))
        self.assertTrue(any("green" in m["text"] for m in app.memory.search("favourite colour", k=10)))
        self.assertIn("don't have a memory", app.registry.get("memory.forget_about").fn(text="my bike lock"))
        app.reminders.add("in 2 hours", "call the bank")
        app.reminders.add("in 3 hours", "water the plants")
        cancel = app.registry.get("reminder.cancel").fn
        self.assertIn("cancelled", cancel(text="the bank"))
        self.assertIn("water the plants", app.reminders.list())
        self.assertNotIn("call the bank", app.reminders.list())
        self.assertIn("Cancelled all 1 reminder", cancel(all=True))
        self.assertEqual(app.reminders.list(), "No active reminders.")
        self.assertEqual(app.registry.get("reminder.cancel").risk({"all": True})[0], 2)
        self.assertEqual(offline.intent("wake me up at 7am")["args"], {"when": "at 7am", "text": "Wake up!"})

    def test_timer_left_and_cancel(self):
        app = self.make_app()
        self.assertEqual(app.registry.get("timer.left").fn(), "No timer is running.")
        app.reminders.add("in 5 minutes", "timer finished")
        app.reminders.add("in 1 hour", "call the bank")                       # not a timer: left alone
        left = app.registry.get("timer.left").fn()
        self.assertRegex(left, r"Timer: [45]m \d\ds left \(rings at \d\d:\d\d\)\.")
        self.assertIn("Cancelled the timer (checked)", app.registry.get("timer.cancel").fn())
        self.assertIn("call the bank", app.reminders.list())
        for q, tool in (("how much time is left on my timer", "timer.left"), ("cancel the timer", "timer.cancel"),
                        ("check my calendar", "calendar.today")):
            self.assertEqual(offline.intent(q)["tool"], tool, q)


if __name__ == "__main__":
    unittest.main()
