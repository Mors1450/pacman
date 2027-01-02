"""Recommendations from stated preferences only (blueprint 488). Real memory store, scripted model (labelled MOCK)."""
import json
import types
import unittest

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.intel import mediarec as R


class Router:                                          # MOCK model
    def __init__(self, picks, backend="ollama"):
        self.picks, self.backend, self.asks = picks, backend, []

    def complete(self, messages, system, **kw):
        self.asks.append((messages[-1]["content"], system))
        return types.SimpleNamespace(text=json.dumps({"picks": self.picks}) if not isinstance(self.picks, str) else self.picks,
                                     backend=self.backend)


class Recs(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        mem = self.app.memory
        mem.add("User loves Radiohead and moody indie rock", kind="preference")
        mem.add("User doesn't like horror films", kind="preference")
        mem.add("User prefers dark mode in every app", kind="preference")          # not about media: never sent
        mem.add("User's dentist is on Tuesday", kind="fact")

    def test_only_media_preferences_are_used(self):
        prefs = R.stated(self.app.memory)
        self.assertEqual(len(prefs), 2)
        self.assertTrue(all("dark mode" not in p and "dentist" not in p for p in prefs))

    def test_picks_must_cite_a_statement_and_avoid_dislikes(self):
        prefs = R.stated(self.app.memory)
        rh = next(i for i, p in enumerate(prefs, 1) if "Radiohead" in p)
        picks = [{"title": "In Rainbows", "by": "Radiohead", "year": "2007", "because": [rh], "why": "Their warmest record"},
                 {"title": "The Conjuring", "by": "James Wan", "year": "2013", "because": [rh], "why": "A great horror film"},
                 {"title": "Made Up Album", "by": "Nobody", "because": [], "why": "trust me"},
                 {"title": "Ghost Pick", "because": [9], "why": "cites a statement that doesn't exist"}]
        r = Router(picks)
        out = R.recommend(r, self.app.memory, "music")
        self.assertIn("In Rainbows (Radiohead - 2007): Their warmest record", out)
        self.assertIn('because you said: "User loves Radiohead and moody indie rock"', out)
        self.assertNotIn("Conjuring", out)                         # close to a stated dislike
        self.assertNotIn("Made Up Album", out)
        self.assertNotIn("Ghost Pick", out)
        self.assertIn("3 suggestions left out", out)
        self.assertIn("No watch or listening history was used", out)
        ask, system = r.asks[0]
        self.assertIn("music (artists or albums)", ask)
        self.assertNotIn("dark mode", ask)
        self.assertNotIn("dentist", ask)
        self.assertIn("Never pick something the user said they dislike", system)

    def test_no_preferences_no_model_no_picks(self):
        empty = types.SimpleNamespace(_live=lambda kind, n: [])              # MOCK memory with no preferences
        r = Router([])
        self.assertIn("I don't have any of that yet", R.recommend(r, empty, "movie"))
        self.assertEqual(r.asks, [])                                # nothing sent when there's nothing to go on
        self.assertIn("No AI model is available", R.recommend(Router([], backend="offline"), self.app.memory))
        self.assertIn("didn't give usable suggestions", R.recommend(Router("nope"), self.app.memory))
        self.assertIn("None of the suggestions followed", R.recommend(Router([{"title": "X", "because": []}]), self.app.memory))

    def test_routing(self):
        cases = {"what should i watch tonight": {"kind": "watch", "mood": ""},
                 "recommend a podcast for my commute": {"kind": "podcast", "mood": "my commute"},
                 "suggest some music": {"kind": "music", "mood": ""}}
        for text, args in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), ("media.recommend", args), text)


if __name__ == "__main__":
    unittest.main()
