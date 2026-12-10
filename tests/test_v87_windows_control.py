"""Window control by voice (from the list the user asked for). The Win32 calls are faked here (labelled mock); the real
ones run in the Windows CI desktop tests."""
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.ext.registry import CallContext


class Phrases(PMCase):
    def test_routing(self):
        I = offline.intent
        self.assertEqual(I("put chrome on the left and discord on the right")["args"], {"left": "chrome", "right": "discord"})
        self.assertEqual(I("put discord on the right and chrome on the left")["args"], {"left": "chrome", "right": "discord"})
        self.assertEqual(I("minimize everything")["tool"], "window.show_desktop")      # not a window called "everything"
        self.assertEqual(I("show desktop")["tool"], "window.show_desktop")             # not the Desktop folder
        self.assertEqual(I("pull up my desktop")["tool"], "app.open_path")             # ...which is still reachable
        self.assertEqual(I("move this to my other monitor")["args"], {"action": "monitor"})
        self.assertEqual(I("move spotify to the other screen")["args"], {"action": "monitor", "title": "spotify"})
        self.assertEqual(I("close this window")["args"], {"action": "close"})        # not a window called "this"
        self.assertEqual(I("make chrome full screen")["args"], {"action": "maximize", "title": "chrome"})

    def test_side_by_side_moves_both(self):
        app = self.make_app()
        moved = []
        with mock.patch("pacman_ai.winapp.control_win.window", side_effect=lambda a, t="": moved.append((a, t)) or f"Put {t} on the {a}."):   # Win32 move stubbed
            r = app.registry.call("window.side_by_side", {"left": "chrome", "right": "discord"}, CallContext(approver=AlwaysYes()))
        self.assertEqual(moved, [("left", "chrome"), ("right", "discord")])
        self.assertEqual(r.output, "Put chrome on the left and discord on the right.")
        with mock.patch("pacman_ai.winapp.control_win.window", side_effect=lambda a, t="": f"Put {t} on the {a}." if a == "left"
                        else f"I asked Windows to {a} {t}, but the window didn't change (the app may not allow resizing)."):
            r = app.registry.call("window.side_by_side", {"left": "chrome", "right": "discord"}, CallContext(approver=AlwaysYes()))
        self.assertIn("didn't change", r.output)                              # a failed half is never reported as done

    def test_geometry(self):
        from pacman_ai.winapp.control_win import snap_geometry
        self.assertEqual(snap_geometry("left", (0, 0, 1920, 1040)), (0, 0, 960, 1040))
        self.assertEqual(snap_geometry("right", (0, 0, 1920, 1040)), (960, 0, 960, 1040))
