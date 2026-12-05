import base  # noqa: F401  (puts the project on sys.path)
import unittest

from pacman_ai.interface.disfluency import clean, is_unfinished
from pacman_ai.interface.voice import BargeIn


class Disfluency(unittest.TestCase):
    def test_fillers_and_stutters(self):
        self.assertEqual(clean("um open open firefox"), "open firefox")
        self.assertEqual(clean("what's the weather you know like in london"), "what's the weather like in london")
        self.assertEqual(clean("uh uh remind me to call mom"), "remind me to call mom")

    def test_self_corrections_last_version_wins(self):
        self.assertEqual(clean("open chrome no wait firefox"), "open firefox")
        self.assertEqual(clean("set a timer for five no wait ten minutes"), "set a timer for ten minutes")
        self.assertEqual(clean("volume to fifty sorry I meant thirty"), "volume to thirty")
        self.assertEqual(clean("play some music scratch that play jazz"), "play jazz")

    def test_never_invents_or_destroys(self):
        for s in ["remind me to call mom", "open firefox", "that that is fine", "turn it off"]:
            self.assertEqual(clean(s), s)
        self.assertEqual(clean("open firefox no wait"), "open firefox")
        self.assertEqual(clean("um"), "um")                 # nothing left: keep what was heard

    def test_trailing_off(self):
        self.assertTrue(is_unfinished("open the"))
        self.assertTrue(is_unfinished("remind me to um"))
        self.assertTrue(is_unfinished("play some..."))
        self.assertFalse(is_unfinished("open firefox"))
        self.assertFalse(is_unfinished(""))


class Interrupting(unittest.TestCase):
    def test_talking_over_pakman_stops_it_quickly(self):
        b = BargeIn(8, 50)
        for _ in range(12):                                  # its own voice, steady
            self.assertFalse(b.feed(800))
        fired = [b.feed(4000) for _ in range(8)]
        self.assertTrue(any(fired))
        self.assertLessEqual(fired.index(True), 5)           # within ~0.25 s of you starting

    def test_its_own_voice_does_not_interrupt_it(self):
        b = BargeIn(6, 50)
        self.assertFalse(any(b.feed(v) for v in [700, 900, 1100, 800, 1000] * 20))


if __name__ == "__main__":
    unittest.main()
