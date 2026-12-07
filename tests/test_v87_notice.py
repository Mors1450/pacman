"""Remembering you without being told (only from your own words; nothing secret-looking)."""
from base import AlwaysYes, PMCase
from pacman_ai.core.notice import notice


class Notice(PMCase):
    def test_what_is_noticed(self):
        got = {f for f, _k, _v in notice("yeah I live in Toronto and I work at Best Buy")}
        self.assertIn("The user lives in Toronto", got)
        self.assertIn("The user works at Best Buy", got)
        self.assertEqual(notice("call me Caleb")[0][0], "The user's name: Caleb")
        self.assertEqual(notice("my favourite artist is Drake")[0][0], "The user's favourite artist: Drake")
        self.assertEqual(notice("I'm a huge Leafs fan")[0][1], "fan")
        self.assertEqual(notice("i love lofi music")[0][0], "The user likes lofi music")

    def test_what_is_not(self):
        for t in ("my password is hunter2 and I live in Toronto", "my card number is 4111 1111", "do you live in Toronto?",
                  "i like it", "i love you", "i like that one"):
            self.assertEqual(notice(t), [], t)

    def test_it_is_remembered_and_feeds_settings(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        app.ask("I live in Toronto, what time is it", approver=AlwaysYes())
        self.assertTrue(any("lives in Toronto" in m["text"] for m in app.memory.recent(20)))
        self.assertEqual(app.cfg.get("briefing.weather_location"), "Toronto")
        app.ask("my favourite team is the Raptors", approver=AlwaysYes())
        self.assertIn(app.cfg.get("sports.team"), ("Raptors", "raptors"))

    def test_untrusted_sources_never_count(self):
        app = self.make_app()
        app.ask("I live in Narnia", approver=AlwaysYes(), source="web")
        self.assertFalse(any("Narnia" in m["text"] for m in app.memory.recent(20)), app.memory.recent(20))
