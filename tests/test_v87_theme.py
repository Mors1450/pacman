"""'turn on dark mode' (fake registry: a labelled mock of winreg; the real one is used on the Windows CI run below)."""
import os
import unittest

from base import PMCase


class FakeReg:
    HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_DWORD = 1, 2, 4, 4

    def __init__(self, light=1):
        self.vals = {"AppsUseLightTheme": light, "SystemUsesLightTheme": light}

    def OpenKey(self, *a):
        reg = self

        class K:
            def __enter__(s): return reg
            def __exit__(s, *x): return False
        return K()

    def QueryValueEx(self, k, name):
        return self.vals[name], 4

    def SetValueEx(self, k, name, _r, _t, v):
        self.vals[name] = v


class Theme(PMCase):
    def test_dark_light_toggle_status(self):
        from pacman_ai.winapp.control_win import theme
        r = FakeReg(light=1)
        self.assertEqual(theme("dark", r), "Switched Windows to dark mode.")
        self.assertEqual(r.vals, {"AppsUseLightTheme": 0, "SystemUsesLightTheme": 0})
        self.assertIn("already in dark", theme("dark", r))
        self.assertEqual(theme("toggle", r), "Switched Windows to light mode.")
        self.assertEqual(theme("status", r), "Windows is in light mode.")
        with self.assertRaises(ValueError):
            theme("purple", r)

    @unittest.skipUnless(os.name == "nt", "real Windows registry")
    def test_real_registry_round_trip(self):
        from pacman_ai.winapp.control_win import theme
        before = theme("status")
        original_dark = "dark" in before
        target = "light" if original_dark else "dark"
        try:
            theme(target)
        except PermissionError as e:
            self.skipTest(f"Windows denied access to change the current-user theme: {e}")
        try:
            self.assertEqual(theme("status"), f"Windows is in {target} mode.")
        finally:
            theme("dark" if original_dark else "light")
