"""Per-app input permissions (blueprint 124). Policy decisions are pure; the guard is exercised through desktop_win with a
FAKE window identity (labelled). CI-Windows: a real keypress into Pakman's own process window is refused."""
import os
import unittest
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.core import specialists as SP
from pacman_ai.ext.registry import CallContext
from pacman_ai.winapp import apppolicy as P
from pacman_ai.winapp import desktop_win as D


class Decide(PMCase):
    def test_own_window_security_surfaces_block_and_allow_lists(self):
        app = self.make_app()
        cfg = app.cfg
        self.assertIn("Pakman's own window", P.decide("pakman.exe", 77, cfg, own_pid=77))
        self.assertIn("never controlled", P.decide("KeePassXC.exe", 5, cfg, own_pid=1))
        self.assertIn("never controlled", P.decide("consent.exe", 5, cfg, own_pid=1))
        self.assertEqual(P.decide("notepad.exe", 5, cfg, own_pid=1), "")
        self.assertIn("won't name", P.decide("", 5, cfg, own_pid=1))
        P.block(cfg, "Discord")
        self.assertIn("blocked list", P.decide("discord.exe", 5, cfg, own_pid=1))
        self.assertEqual(P.unblock(cfg, "discord"), "Pakman may type into and click discord.exe again.")
        cfg.set("control.allowed_apps", ["notepad", "code.exe"])
        self.assertEqual(P.decide("Code.exe", 5, cfg, own_pid=1), "")
        self.assertIn("only these apps are allowed", P.decide("chrome.exe", 5, cfg, own_pid=1))
        with self.assertRaises(PermissionError):
            P.unblock(cfg, "1password")
        self.assertIn("ONLY code.exe, notepad.exe", P.describe(cfg))

    def test_the_guard_refuses_before_any_input_is_sent(self):
        app = self.make_app()
        P.block(app.cfg, "discord")
        with mock.patch.object(D, "_proc_name", lambda h: "discord.exe"), mock.patch.object(D, "window_pid", lambda h: 4242), \
                mock.patch.object(D, "window_exists", lambda h: True):
            with self.assertRaises(PermissionError) as e:
                D.guard_input(1234, "type")
        self.assertIn("Pakman won't type into discord.exe", str(e.exception))
        with mock.patch.object(D, "_proc_name", lambda h: "notepad.exe"), mock.patch.object(D, "window_pid", lambda h: 4242), \
                mock.patch.object(D, "window_exists", lambda h: True):
            D.guard_input(1234, "type")                                  # allowed: no exception
        with mock.patch.object(D, "window_exists", lambda h: False):
            D.guard_input(1234, "type")                                  # a closed window: nothing to guard, the action reports it

    def test_loosening_is_the_users_call(self):
        app = self.make_app()
        self.assertGreaterEqual(app.registry.get("control.allow_app").risk({"app": "discord"})[0], 3)     # it asks
        for sp in SP.SPECIALISTS.values():
            self.assertFalse(sp.allows("control.allow_app"), sp.id)
            self.assertFalse(sp.allows("control.block_app"), sp.id)

    def test_phrases(self):
        cases = {"don't let pakman control discord": ("control.block_app", {"app": "discord"}),
                 "never type into steam": ("control.block_app", {"app": "steam"}),
                 "allow pakman to control discord": ("control.allow_app", {"app": "discord"}),
                 "which apps can pakman control": ("control.apps", {})}
        for q, (tool, args) in cases.items():
            self.assertEqual(offline.intent(q), {"tool": tool, "args": args}, q)


@unittest.skipUnless(os.name == "nt", "real windows and real key injection")
class RealOwnWindow(PMCase):
    """CI-Windows: a real top-level window owned by THIS process (standing in for Pakman's UI) refuses injected keys."""
    def test_keys_into_our_own_window_are_refused(self):
        import ctypes
        app = self.make_app()
        u = ctypes.windll.user32
        u.CreateWindowExW.restype = ctypes.c_void_p
        u.CreateWindowExW.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        h = u.CreateWindowExW(0, "STATIC", "Pakman policy test", 0x10000000, 10, 10, 200, 100, None, None, None, None)
        self.assertTrue(h)
        try:
            self.assertEqual(D.window_pid(h), os.getpid())
            with self.assertRaises(PermissionError) as e:
                D.guard_input(h, "type")
            self.assertIn("Pakman's own window", str(e.exception))
        finally:
            u.DestroyWindow.argtypes = [ctypes.c_void_p]
            u.DestroyWindow(ctypes.c_void_p(h))
