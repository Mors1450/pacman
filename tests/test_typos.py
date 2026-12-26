"""Typing fast with typos (how the owner types). Measured before: 'open my downlaods' opened an app called 'my downlaods',
'open file exploer' tried to READ a document 'exploer', 'whats my batery' / 'restat my computer' weren't understood, and
'play lofi on youtub' searched 'lofi on youtub'. A typo is retried only when the first match was a catch-all; specific matches
('find the file i downloaded yesterday') are never second-guessed. Real parser."""
from base import PMCase
from pacman_ai.core import offline


class Typos(PMCase):
    def test_typos_reach_the_right_tool(self):
        i = offline.intent
        self.assertEqual(i("open my downlaods")["tool"], "app.open_path")
        self.assertEqual(i("open file exploer")["args"], {"name": "explorer"})
        self.assertEqual(i("whats my batery")["tool"], "system.info")
        self.assertEqual(i("restat my computer")["args"], {"action": "reboot"})
        self.assertEqual(i("play lofi on youtub")["args"]["service"], "youtube")
        self.assertEqual(i("opne spotify")["args"]["service"], "spotify")

    def test_specific_matches_and_real_words_are_left_alone(self):
        i = offline.intent
        self.assertEqual(i("find the file i downloaded yesterday")["tool"], "files.recent")
        self.assertEqual(i("play the weeknd")["args"]["query"], "the weeknd")
        self.assertEqual(offline.normalize("open word and then type my essay"), "open word and then type my essay")
        self.assertEqual(i("call me and tell me the build failed")["tool"], "telephony.call_me")


class SpokenMath(PMCase):
    """Arithmetic in words reaches the SAME safe calculator (words become symbols; the evaluator still decides what's allowed)."""

    def test_spoken_math(self):
        from pacman_ai.computer import mathlab as m
        for q, want in (("what is 12 times 7", "84"), ("what's 2 to the power of 10", "1024"), ("square root of 144", "12"),
                        ("what's 3/4 as a decimal", "0.75"), ("split 120 between 4 people", "30"), ("what's a 20% tip on $60", "12")):
            it = offline.intent(q)
            self.assertEqual(it["tool"], "math.calc", q)
            self.assertTrue(m.calc(it["args"]["expression"]).endswith("= " + want), q)
        self.assertIsNone(offline.intent("what is love"))
        with self.assertRaises(Exception):
            m.calc("__import__('os') times 2")                                  # still the safe evaluator


class SaysHowItReadATypo(PMCase):
    """Blueprint 25: when the instant path acts on a typo-fixed reading, the answer says which reading it used."""
    def test_reading_is_shown(self):
        app = self.make_app()
        out = app.ask("what tiem is it").answer
        self.assertTrue(out.startswith('(I read that as "what time is it".)'), out)
        self.assertNotIn("I read that as", app.ask("what time is it").answer)
