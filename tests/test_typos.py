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
