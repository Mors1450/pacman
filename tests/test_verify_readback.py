"""Read-back checks for common Director steps (core/verifyact.py): volume, dark/light mode and closing an app are true only
when Windows says so. The Windows readers are labelled FAKES here; on Windows the defaults read control_win / the window list."""
import unittest

from pacman_ai.core.verifyact import Verifier


class ReadBack(unittest.TestCase):
    def v(self, vol=(30, False), theme="dark", titles=()):
        x = Verifier(sleep=lambda s: None)
        x.volume_state, x.theme_state, x.titles = (lambda: vol), (lambda: theme), (lambda: list(titles))
        return x

    def test_volume(self):
        self.assertEqual(self.v(vol=(31, False)).check("system.volume", {"action": "set", "level": "30"}, "")[0], True)
        ok, why = self.v(vol=(55, False)).check("system.volume", {"action": "set", "level": 30}, "")
        self.assertFalse(ok)
        self.assertIn("55%", why)
        self.assertTrue(self.v(vol=(30, True)).check("system.volume", {"action": "mute"}, "")[0])
        self.assertFalse(self.v(vol=(30, False)).check("system.volume", {"action": "mute"}, "")[0])
        self.assertIsNone(self.v().check("system.volume", {"action": "up"}, ""))      # no fixed target: no claim

    def test_theme(self):
        self.assertTrue(self.v(theme="dark").check("system.theme", {"mode": "dark"}, "")[0])
        self.assertFalse(self.v(theme="light").check("system.theme", {"mode": "dark"}, "")[0])
        self.assertIsNone(self.v().check("system.theme", {"mode": "toggle"}, ""))

    def test_app_closed(self):
        self.assertTrue(self.v(titles=["Notes - Notepad"]).check("app.close", {"title": "spotify"}, "")[0])
        ok, why = self.v(titles=["Spotify Premium"]).check("app.close", {"title": "spotify"}, "")
        self.assertFalse(ok)
        self.assertIn("still open", why)


class InAMission(unittest.TestCase):
    """A Director-style mission: the step is 'verified' only by the read-back, and a wrong read-back fails it (no false done)."""
    def test_a_volume_step_that_did_not_take_is_not_done(self):
        import sys
        sys.path.insert(0, __import__("os").path.dirname(__file__))
        from base import PMCase
        from pacman_ai.ext.registry import Tool

        class T(PMCase):
            def runTest(self):
                pass
        t = T()
        t.setUp()
        try:
            app = t.make_app()
            app.registry.register(Tool("system.volume", "FAKE volume", {"action": "a", "level?": "l"}, lambda action, level=50: "volume set", 0, "test"))
            app.orchestrator.verifier.volume_state = lambda: (80, False)            # FAKE Windows reading: it didn't change
            rt = app.opmissions
            mid = rt.create("volume", [{"tool": "system.volume", "args": {"action": "set", "level": "30"}}], specialist="windows_operator",
                            interactive=False, start=True)
            self.assertNotEqual(rt.wait(mid, 20), "completed")
            s = rt._steps(mid)[0]
            self.assertEqual(s["status"], "failed")
            self.assertIn("80%", s["error"])
            app.orchestrator.verifier.volume_state = lambda: (30, False)
            mid = rt.create("volume", [{"tool": "system.volume", "args": {"action": "set", "level": "30"}}], specialist="windows_operator",
                            interactive=False, start=True)
            self.assertEqual(rt.wait(mid, 20), "completed")
            self.assertIn("passed", rt._steps(mid)[0]["verification"])
        finally:
            t.tearDown()
            t.doCleanups()


if __name__ == "__main__":
    unittest.main()
