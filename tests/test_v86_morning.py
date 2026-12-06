"""Good-morning briefing: decision rules (no real clock: times are passed in) and one real run through the GUI transcript."""
import time
import types

from base import PMCase


def at(h, m=0, day=7):
    return time.mktime((2026, 12, day, h, m, 0, 0, 0, -1))


class T(PMCase):
    def test_rules(self):
        from pacman_ai.winapp.morning import morning_due
        app = self.make_app()
        c = app.cfg
        c.set("briefing.morning", "time")
        c.set("briefing.morning_time", "07:30")
        self.assertFalse(morning_due(c, at(7, 0), 0, "", 0))
        self.assertTrue(morning_due(c, at(7, 45), 0, "", 0))
        self.assertFalse(morning_due(c, at(21, 0), 0, "", 0))                 # PC was off all morning: not at 9 pm
        self.assertFalse(morning_due(c, at(7, 45), 0, "2026-12-07", 0))       # already done today
        c.set("briefing.morning", "wake")
        self.assertTrue(morning_due(c, at(8), 5, "", 5 * 3600))               # back after a night away
        self.assertFalse(morning_due(c, at(8), 5, "", 600))                   # only stepped away 10 minutes
        self.assertFalse(morning_due(c, at(15), 5, "", 5 * 3600))             # afternoon
        c.set("briefing.morning", "off")
        self.assertFalse(morning_due(c, at(8), 5, "", 5 * 3600))

    def test_tick_briefs_once_shows_and_speaks(self):
        from pacman_ai.winapp.gui import GuiApi
        from pacman_ai.winapp.morning import Morning
        app = self.make_app()
        app.voice = None
        said = []
        app._tts = types.SimpleNamespace(speak=lambda t, follow=True: said.append(t), is_busy=lambda: False, shut_up=lambda: None)   # labelled mock speaker
        app.cfg.set("briefing.morning", "wake")
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        idle = [5 * 3600]
        m = Morning(g, idle_fn=lambda: idle[0])
        self.assertFalse(m.tick(at(8)))                    # first reading: away 5 h
        idle[0] = 3
        self.assertTrue(m.tick(at(8, 1)))                  # you touched the PC
        self.assertTrue(said)
        self.assertTrue(any(x["who"] == "pacman" for x in g.transcript))
        idle[0] = 5 * 3600
        m.tick(at(9))
        idle[0] = 3
        self.assertFalse(m.tick(at(9, 1)))                 # once a day


class Settings(PMCase):
    def test_turning_headlines_on_gives_working_feeds_and_weather_city_saves(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g.setting({"key": "briefing.news", "value": True})
        self.assertTrue(app.news.feeds())
        g.setting({"key": "briefing.weather_location", "value": "Toronto"})
        self.assertEqual(app.cfg.get("briefing.weather_location"), "Toronto")

    def test_morning_briefing_brings_the_window_up_and_sets_the_sphere(self):
        from pacman_ai.winapp.gui import GuiApi
        from pacman_ai.winapp.morning import Morning
        app = self.make_app()
        app.voice = None
        app._tts = types.SimpleNamespace(speak=lambda t, follow=True: None, is_busy=lambda: False, shut_up=lambda: None)   # labelled mock
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        shown = []
        Morning(g, idle_fn=lambda: 0, on_show=lambda: shown.append(1)).brief("morning")
        self.assertEqual(shown, [1])
        self.assertGreater(g.morning_until, time.time())


class GoodNight(PMCase):
    def test_good_night_gives_tomorrows_rundown(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        app.cfg.set("brain.smalltalk", True)
        app.reminders.add("tomorrow at 9am", "dentist")
        gid = app.goals.add("Pakman")
        app.goals.add("ship it", parent_id=gid)
        r = app.ask("good night").answer
        self.assertIn("dentist", r)
        self.assertIn("1 task still open", r)
