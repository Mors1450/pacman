"""Hands-off guard (blueprint 111/122/123): Pakman's own injected input is ignored; your real key press, click or mouse
movement makes the desktop session stop and hand back control. The real low-level hooks are exercised on Windows CI."""
import os
import time
import unittest

from base import PMCase

from pacman_ai.winapp import takeover as T


class DetectorLogic(unittest.TestCase):
    def test_injected_input_is_ignored(self):
        d = T.Detector(40)
        d.key(T.WM_KEYDOWN, T.LLKHF_INJECTED)
        d.mouse(0x0201, 10, 10, T.LLMHF_INJECTED)
        d.mouse(T.WM_MOUSEMOVE, 0, 0, T.LLMHF_INJECTED)
        d.mouse(T.WM_MOUSEMOVE, 900, 900, T.LLMHF_INJECTED)
        self.assertEqual(d.taken(), "")

    def test_real_key_click_and_big_move(self):
        d = T.Detector(40)
        d.key(T.WM_KEYDOWN, 0)
        self.assertEqual(d.taken(), "you pressed a key")
        d.reset()
        d.mouse(0x0204, 5, 5, 0)
        self.assertEqual(d.taken(), "you used the mouse")
        d.reset()
        d.mouse(T.WM_MOUSEMOVE, 100, 100, 0)
        d.mouse(T.WM_MOUSEMOVE, 120, 110, 0)                    # a small nudge (desk bump) is not a takeover
        self.assertEqual(d.taken(), "")
        d.mouse(T.WM_MOUSEMOVE, 160, 140, 0)
        self.assertEqual(d.taken(), "you moved the mouse")

    def test_key_up_alone_is_not_a_takeover(self):
        d = T.Detector()
        d.key(0x0101, 0)                                          # WM_KEYUP (e.g. releasing a key held before the session)
        self.assertEqual(d.taken(), "")


class FakeGuard:
    """Labelled stand-in for the hook guard: says 'taken' after N checks."""
    def __init__(self, after):
        self.after, self.n, self.armed, self.disarmed = after, 0, 0, 0

    def arm(self):
        self.armed += 1

    def disarm(self):
        self.disarmed += 1

    def taken(self):
        self.n += 1
        return "you moved the mouse" if self.n > self.after else ""


class ScreenSessionHandsBack(PMCase):
    def test_session_stops_and_says_so_when_you_take_over(self):
        from test_computer_agent import make_agent
        app = self.make_app()
        ag, _router, done = make_agent(app, [{"action": "wait", "seconds": 0}] * 5)
        ag.takeover = FakeGuard(after=2)
        out = ag.run("tidy windows", 5)
        self.assertTrue(out.startswith("Paused: you moved the mouse"), out)
        self.assertEqual((ag.takeover.armed, ag.takeover.disarmed), (1, 1))
        self.assertTrue(any(e.get("kind") == "screen_takeover" for e in ag.audit.tail(10)) if ag.audit else True)

    def test_can_be_switched_off(self):
        from test_computer_agent import make_agent
        app = self.make_app()
        app.cfg.set("screen_agent.pause_on_user_input", False)
        ag, _router, _done = make_agent(app, [{"action": "done", "summary": "ok"}])
        ag.takeover = FakeGuard(after=0)
        out = ag.run("x", 2)
        self.assertTrue(out.startswith("Done"), out)
        self.assertEqual(ag.takeover.armed, 0)


class TypingStops(unittest.TestCase):
    def test_type_text_checks_the_guard(self):
        from pacman_ai.winapp import desktop_win
        src = open(desktop_win.__file__, encoding="utf-8").read()
        self.assertIn("if USER_TOOK_OVER():", src)                # wired next to the Emergency Stop check


@unittest.skipUnless(os.name == "nt", "installs real low-level hooks")
class RealHooks(unittest.TestCase):
    def test_injected_input_does_not_trip_but_the_guard_runs(self):
        import ctypes
        g = T.Guard(40)
        self.assertTrue(g.arm(), g.error)
        try:
            u = ctypes.windll.user32
            u.mouse_event(0x0001, 200, 0, 0, 0)                   # MOUSEEVENTF_MOVE: injected, like Pakman's own clicks
            u.mouse_event(0x0001, -200, 0, 0, 0)
            time.sleep(0.5)
            self.assertEqual(g.taken(), "")
        finally:
            g.disarm()
        self.assertIsNone(g._thread)


if __name__ == "__main__":
    unittest.main()
