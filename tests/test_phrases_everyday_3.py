"""First-ten-minutes requests that used to go wrong or nowhere (unit, parser only)."""
import unittest

from pacman_ai.core import offline


class Everyday3(unittest.TestCase):
    def test_open_a_site_and_search_it_is_one_job(self):
        i = offline.intent
        self.assertEqual(i("open youtube and search for lofi")["args"], {"action": "search", "service": "youtube", "query": "lofi"})
        self.assertEqual(i("go to amazon and search for headphones")["args"]["service"], "amazon")
        self.assertIsNone(i("open notepad and search for x"))          # not a site with a search: the Director splits it

    def test_undo_and_slow(self):
        self.assertEqual(offline.intent("undo that")["tool"], "undo.last")
        self.assertEqual(offline.intent("undo the organize")["tool"], "files.organize_undo")   # a specific undo still wins
        self.assertEqual(offline.intent("is my computer running slow")["tool"], "pc.slow")


if __name__ == "__main__":
    unittest.main()
