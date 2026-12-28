"""Everyday phrases routed without a model (27-28 Dec batch): settings pages, sound output, force-close, Wi-Fi, a lock
that was asked for later (never now), and 'open X and go to Y' left to the Director as two steps."""
import unittest

from base import PMCase

from pacman_ai.core import director, offline


class Routes(unittest.TestCase):
    def test_routes(self):
        i = offline.intent
        for q, want in (("open display settings", ("system.settings", {"page": "display"})),
                        ("open settings for display", ("system.settings", {"page": "display"})),
                        ("make text bigger in windows", ("system.settings", {"page": "accessibility"})),
                        ("switch to my headphones", ("audio.set_default", {"kind": "output", "name": "headphones"})),
                        ("switch the sound to speakers", ("audio.set_default", {"kind": "output", "name": "speakers"})),
                        ("force close chrome", ("app.kill", {"name": "chrome"})),
                        ("end task chrome", ("app.kill", {"name": "chrome"})),
                        ("what's my wifi called", ("net.diagnose", {})),
                        ("lock the screen", ("system.lock", {}))):
            got = i(q)
            self.assertEqual((got["tool"], got["args"]), want, q)
        self.assertEqual(i("switch to chrome")["tool"], "app.focus")             # a window, not a sound device
        self.assertIsNone(i("lock the screen in 5 minutes"))                     # never locks NOW when asked for later
        self.assertIsNone(i("end the call"))
        self.assertEqual(i("play lofi on youtube")["tool"], "service.go")


class TwoSteps(PMCase):
    def test_open_app_and_go_to_site(self):
        app = self.make_app()
        self.assertIsNone(offline.intent("open chrome and go to youtube.com"))   # used to be a YouTube search for 'chrome and go to .com'
        steps = director.parser_plan("open chrome and go to youtube.com", offline.intent, app.registry)
        self.assertEqual([(s["tool"], s["args"]) for s in steps],
                         [("app.open", {"name": "chrome"}), ("browser.open", {"url": "https://youtube.com"})])


if __name__ == "__main__":
    unittest.main()
