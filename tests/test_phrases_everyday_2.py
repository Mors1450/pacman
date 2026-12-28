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
        self.assertEqual(i("switch to chrome")["tool"], "app.focus")
        self.assertEqual(i("which window is in front")["tool"], "screen.context")             # a window, not a sound device
        self.assertEqual(i("lock the screen in 5 minutes")["args"], {"minutes": 5})   # later, never now
        self.assertEqual(i("cancel the lock")["tool"], "system.cancel_lock")
        self.assertIsNone(i("end the call"))
        self.assertEqual(i("play lofi on youtube")["tool"], "service.go")


class DelayedLock(PMCase):
    def test_waits_then_locks_and_can_be_cancelled(self):
        import time
        from unittest import mock
        from pacman_ai.computer import desk
        app = self.make_app()
        locked = []
        with mock.patch.object(desk, "lock", lambda: locked.append(1) or "locked"):
            out = app.registry.get("system.lock").fn(minutes=0.01)            # 0.6 s
            self.assertIn("lock the screen in 0.01 minute", out)
            self.assertEqual(locked, [])                                     # not now
            time.sleep(1.2)
            self.assertEqual(locked, [1])
            app.registry.get("system.lock").fn(minutes=0.01)
            self.assertIn("Cancelled", app.registry.get("system.cancel_lock").fn())
            time.sleep(1.0)
            self.assertEqual(locked, [1])                                    # the cancelled one never fired
            self.assertIn("no lock waiting", app.registry.get("system.cancel_lock").fn())
            app.registry.get("system.lock").fn(minutes=0.01)
            app.bus.publish("estop")                                         # Emergency Stop cancels it too
            time.sleep(1.0)
            self.assertEqual(locked, [1])
            self.assertEqual(app.registry.get("system.lock").fn(), "locked")    # plain 'lock the screen' is immediate


class TwoSteps(PMCase):
    def test_open_app_and_go_to_site(self):
        app = self.make_app()
        self.assertIsNone(offline.intent("open chrome and go to youtube.com"))   # used to be a YouTube search for 'chrome and go to .com'
        steps = director.parser_plan("open chrome and go to youtube.com", offline.intent, app.registry)
        self.assertEqual([(s["tool"], s["args"]) for s in steps],
                         [("app.open", {"name": "chrome"}), ("browser.open", {"url": "https://youtube.com"})])


if __name__ == "__main__":
    unittest.main()
