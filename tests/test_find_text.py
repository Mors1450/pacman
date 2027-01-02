"""Finding words in the window you're using (winapp/findtext.py) and picking that window when Pakman itself is in front
(core/observe.user_window). FAKE UIA trees and z-orders (labelled); the real Edge run is in test_find_text_win.py."""
import unittest

from pacman_ai.core import observe, offline
from pacman_ai.winapp import findtext as F

PAGE = {"window": {"title": "Cat facts - Microsoft\u200b Edge"}, "elements": [
    {"type": "Text", "name": "Cats sleep 16 hours a day. Cats purr."},
    {"type": "Button", "name": "Submit"},
    {"type": "Hyperlink", "name": "More about cats"},
    {"type": "Edit", "name": "Password", "value": "cats123", "password": True},
    {"type": "Edit", "name": "Search", "value": "dogs"},
]}


class Find(unittest.TestCase):
    def find(self, text):
        return F.find(text, hwnd=7, elements=lambda h, n: PAGE)

    def test_counts_and_places(self):
        r = self.find("cats")
        self.assertEqual(r["matches"], 3)                          # two in the text, one in the link; never the password box
        out = F.describe(r)
        self.assertIn('Found "cats" 3 times', out)
        self.assertIn("Cat facts - Microsoft Edge", out)                 # Edge's zero-width space is dropped (CI run 52221957567)
        self.assertNotIn("cats123", out)

    def test_role_words_mean_a_control_of_that_kind(self):
        self.assertEqual(self.find("submit button")["matches"], 1)
        self.assertEqual(self.find("cats button")["matches"], 0)
        self.assertEqual(self.find("dogs field")["matches"], 1)

    def test_absent_is_said_honestly(self):
        out = F.describe(self.find("giraffe"))
        self.assertIn("I don't see", out)
        self.assertIn("OCR", out)                                  # pictures aren't in the tree: says so
        with self.assertRaises(ValueError):
            self.find("  ")


class UserWindow(unittest.TestCase):
    """z-order: 10 (Pakman, pid 1) -> 11 (Pakman tooltip) -> 12 (hidden) -> 13 (Notepad, pid 5)."""
    def pick(self, front):
        nxt = {10: 11, 11: 12, 12: 13, 13: 0}
        pid = {10: 1, 11: 1, 12: 5, 13: 5, 20: 9}
        return observe.user_window(own_pid=1, foreground=lambda: front, next_window=lambda h: nxt.get(h, 0),
                                   pid_of=lambda h: pid.get(h, 0), usable=lambda h: h != 12)

    def test_behind_pakman(self):
        self.assertEqual(self.pick(10), 13)

    def test_front_window_when_it_isnt_pakman(self):
        self.assertEqual(self.pick(20), 20)


class Phrases(unittest.TestCase):
    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("find cats on this page"), {"tool": "screen.find_text", "args": {"text": "cats"}})
        self.assertEqual(i("find on this page for cats")["args"], {"text": "cats"})
        self.assertEqual(i("is there a submit button on the screen?")["args"], {"text": "submit button"})
        self.assertEqual(i("find on this page"), {"tool": "app.key", "args": {"combo": "ctrl+f"}})
        for q, combo in (("copy this", "ctrl+c"), ("paste", "ctrl+v"), ("cut this", "ctrl+x"), ("save it", "ctrl+s"),
                         ("print this", "ctrl+p"), ("redo", "ctrl+y")):
            self.assertEqual(i(q), {"tool": "app.key", "args": {"combo": combo}}, q)
        self.assertEqual(i("copy that")["tool"], "clipboard.copy_last")        # Pakman's own last reply, as before


if __name__ == "__main__":
    unittest.main()
