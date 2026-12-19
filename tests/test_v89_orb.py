import os
import time
import unittest

from base import PMCase
from pacman_ai.winapp import orb


class Describe(unittest.TestCase):
    def test_what_the_orb_shows(self):
        self.assertEqual(orb.describe({})["text"], "Idle (mic off)")
        self.assertEqual(orb.describe({})["dot"], orb.GREY)
        self.assertEqual(orb.describe({"listening": True})["dot"], orb.GREEN)
        self.assertEqual(orb.describe({"listening": True, "hearing": True})["dot"], orb.RED)
        self.assertEqual(orb.describe({"listening": True, "speaking": True})["dot"], orb.AMBER)
        v = orb.describe({"busy": True, "status": "Reading classroom.google.com", "browser": True, "listening": True})
        self.assertEqual(v["text"], "Reading classroom.google.com")
        self.assertEqual(v["badges"], ["WEB"])
        self.assertEqual(orb.describe({"busy": True, "approvals": 2})["text"], "Waiting for your OK (2)")   # approvals win over busy
        e = orb.describe({"estop": True, "busy": True})
        self.assertIn("emergency stop", e["text"])
        self.assertEqual(e["stop_label"], "resume")
        self.assertLessEqual(len(orb.describe({"busy": True, "status": "x" * 200})["text"]), 48)

    def test_stop_button_is_inside_the_pill(self):
        x1, y1, x2, y2 = orb.Orb.stop_rect()
        self.assertTrue(0 < x1 < x2 <= orb.W and 0 < y1 < y2 <= orb.H)


class FromTheApp(PMCase):
    def test_orb_state_is_cheap_and_honest(self):
        import types
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        s = g.orb_state()
        for k in ("estop", "listening", "hearing", "speaking", "busy", "status", "approvals", "browser", "screen"):
            self.assertIn(k, s)
        self.assertFalse(s["listening"])                                       # no voice started: the light is honest, not green
        self.assertFalse(s["estop"])
        app.guardian.emergency_stop("test")
        self.assertTrue(g.orb_state()["estop"])
        app.guardian.resume()
        self.assertIsNotNone(types)


@unittest.skipUnless(os.name == "nt", "real Win32 window (Unit-Windows evidence)")
class RealOrb(unittest.TestCase):
    def test_window_is_topmost_tool_window_and_clicks_work(self):
        import ctypes
        u = ctypes.windll.user32
        u.GetWindowLongW.restype = ctypes.c_long
        hits = []
        o = orb.Orb(lambda: {"listening": True, "busy": True, "status": "testing"}, lambda: hits.append("stop"), lambda: hits.append("open"), refresh_ms=100)
        self.assertTrue(o.start(), o.error)
        try:
            ex = u.GetWindowLongW(o.hwnd, -20) & 0xFFFFFFFF                     # GWL_EXSTYLE
            self.assertTrue(ex & 0x8, "not topmost")
            self.assertTrue(ex & 0x80, "would show in the taskbar")
            self.assertTrue(ex & 0x08000000, "would steal focus")
            self.assertTrue(u.IsWindowVisible(o.hwnd))
            x1, y1, x2, y2 = o.stop_rect()
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            u.SendMessageW(o.hwnd, 0x0202, 0, (cy << 16) | cx)                  # WM_LBUTTONUP on STOP
            u.SendMessageW(o.hwnd, 0x0202, 0, (20 << 16) | 60)                  # ...and on the body
            self.assertEqual(hits, ["stop", "open"])
            time.sleep(0.3)
            self.assertEqual(o._view["text"], "testing")
        finally:
            o.stop()
        for _ in range(30):
            if o.hwnd is None:
                break
            time.sleep(0.1)
        self.assertIsNone(o.hwnd)

    def test_painting_raises_nothing(self):
        # ctypes reports exceptions inside a window procedure through sys.unraisablehook and carries on - a test only sees
        # them if it listens. (64-bit HDCs passed without argtypes failed every paint this way.)
        import ctypes
        import sys
        seen = []
        old = sys.unraisablehook
        sys.unraisablehook = lambda u: seen.append(f"{u.exc_type.__name__}: {u.exc_value}")
        o = orb.Orb(lambda: {"listening": True, "status": "painting test", "browser": True, "screen": True}, lambda: None, lambda: None, refresh_ms=50)
        try:
            self.assertTrue(o.start(), o.error)
            u = ctypes.WinDLL("user32")
            u.RedrawWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
            for _ in range(5):
                u.RedrawWindow(o.hwnd, None, None, 0x0001 | 0x0100)              # RDW_INVALIDATE | RDW_UPDATENOW: paint right now
                time.sleep(0.1)
        finally:
            o.stop()
            time.sleep(0.3)
            sys.unraisablehook = old
        self.assertEqual(seen, [])

    def test_a_restarted_orb_gets_its_own_clicks(self):
        import ctypes
        u = ctypes.windll.user32
        for round_ in ("first", "second"):                                    # the second orb used to inherit the first one's procedure
            hits = []
            o = orb.Orb(lambda: {"status": round_}, lambda: hits.append("stop"), lambda: hits.append(round_), refresh_ms=100)
            self.assertTrue(o.start(), o.error)
            try:
                u.SendMessageW(o.hwnd, 0x0202, 0, (20 << 16) | 60)
                self.assertEqual(hits, [round_])
            finally:
                o.stop()
            for _ in range(30):
                if o.hwnd is None:
                    break
                time.sleep(0.1)
