"""'who won the game last night' (fake ESPN scoreboards in the documented shape - labelled mock)."""
import io
import json
from datetime import datetime

from base import PMCase
from pacman_ai.intel.sports import Scores


def ev(date, home, away, hs, as_, state, completed, detail):
    return {"date": date, "name": f"{away} at {home}", "status": {"type": {"state": state, "completed": completed, "shortDetail": detail}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": hs, "winner": completed and int(hs) > int(as_), "team": {"displayName": home, "shortDisplayName": home.split()[-1], "name": home.split()[-1], "location": home.rsplit(" ", 1)[0]}},
                {"homeAway": "away", "score": as_, "winner": completed and int(as_) > int(hs), "team": {"displayName": away, "shortDisplayName": away.split()[-1], "name": away.split()[-1], "location": away.rsplit(" ", 1)[0]}}]}]}


def opener(boards, seen=None):
    class R(io.BytesIO):
        def __enter__(s): return s
        def __exit__(s, *a): return False

    def op(req, timeout=0):
        if seen is not None:
            seen.append(req.full_url)
        for league, events in boards.items():
            if f"/{league}/" in req.full_url:
                return R(json.dumps({"events": events}).encode())
        return R(b'{"events": []}')
    return op


NOW = lambda: datetime(2026, 12, 6, 12, 0)                    # noqa: E731 - fixed clock (rule: tests never depend on the real day)


class Sports(PMCase):
    def test_last_nights_win_and_next_game(self):
        app = self.make_app()
        boards = {"hockey/nhl": [ev("2026-12-06T00:00Z", "Toronto Maple Leafs", "Boston Bruins", "4", "2", "post", True, "Final"),
                                 ev("2026-12-08T00:00Z", "Montreal Canadiens", "Toronto Maple Leafs", "0", "0", "pre", False, "12/7 - 7:00 PM EST")]}
        seen = []
        out = Scores(app.cfg, opener(boards, seen), NOW).score("leafs")
        self.assertIn("The Leafs beat the Bruins 4-2", out)
        self.assertIn("Next: the Leafs play the Canadiens", out)
        self.assertTrue(any("dates=20261203-20261208" in u for u in seen))

    def test_loss_and_live(self):
        app = self.make_app()
        lost = {"basketball/nba": [ev("2026-12-05T00:30Z", "Toronto Raptors", "Boston Celtics", "99", "110", "post", True, "Final")]}
        self.assertIn("The Raptors lost to the Celtics 110-99", Scores(app.cfg, opener(lost), NOW).score("raptors"))
        live = {"basketball/nba": [ev("2026-12-06T17:00Z", "Toronto Raptors", "Boston Celtics", "50", "48", "in", False, "Q3 4:12")]}
        self.assertEqual(Scores(app.cfg, opener(live), NOW).score("raptors"), "Raptors vs Celtics is on now: 50-48 (Q3 4:12).")

    def test_my_team_and_unknown(self):
        app = self.make_app()
        self.assertIn("Which team?", Scores(app.cfg, opener({}), NOW).score())
        app.cfg.set("sports.team", "leafs")
        self.assertIn("couldn't find", Scores(app.cfg, opener({}), NOW).score())

    def test_phrases(self):
        from pacman_ai.core import offline
        I = offline.intent
        self.assertEqual(I("who won the game last night")["tool"], "sports.score")
        self.assertEqual(I("did the leafs win last night")["args"], {"team": "leafs"})
        self.assertEqual(I("when is the leafs game")["args"], {"team": "leafs"})
        self.assertEqual(I("my team is the leafs")["args"], {"team": "leafs"})
        self.assertIsNone(I("did you play"))


class NotATeam(PMCase):
    def test_declined_phrases_reach_their_real_rules(self):
        from pacman_ai.core import offline
        I = offline.intent
        self.assertEqual(I("play the game")["tool"], "service.go")
        self.assertEqual(I("text me the score")["tool"], "telephony.text_me")
        self.assertEqual(I("start a new game")["tool"], "app.open")
