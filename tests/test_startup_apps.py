"""Startup apps (blueprint 392): list + turn off/on via StartupApproved, read back, never deleted; machine-wide items refused.
A labelled fake registry everywhere; the real HKCU registry on Windows (CI-Windows evidence, cleans up after itself)."""
import os
import unittest

from pacman_ai.winapp import startup_apps as S

WIN = os.name == "nt"


class FakeReg:
    """MOCK winreg: {(hive, path): {name: data}}."""
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_SET_VALUE, REG_BINARY = "HKCU", "HKLM", 2, 3

    def __init__(self, data):
        self.data = data

    class _K:
        def __init__(self, reg, key):
            self.reg, self.key = reg, key

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, hive, path, *a):
        if (hive, path) not in self.data:
            raise OSError("no key")
        return self._K(self, (hive, path))

    def CreateKeyEx(self, hive, path, *a):
        self.data.setdefault((hive, path), {})
        return self._K(self, (hive, path))

    def EnumValue(self, k, i):
        items = list(self.data[k.key].items())
        if i >= len(items):
            raise OSError("no more")
        return items[i][0], items[i][1], 1

    def QueryValueEx(self, k, name):
        if name not in self.data[k.key]:
            raise OSError("no value")
        return self.data[k.key][name], 3

    def SetValueEx(self, k, name, _r, _t, value):
        self.data[k.key][name] = value


class StartupLogic(unittest.TestCase):
    def setUp(self):
        """The fake registry is the whole picture: point both Startup folders at empty temp folders, so items the test PC
        really has (e.g. CI's all-users 'Service Fabric' shortcut) don't leak in."""
        import tempfile
        from unittest import mock
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = mock.patch.dict(os.environ, {"APPDATA": os.path.join(d, "u"), "ProgramData": os.path.join(d, "m")})
        p.start()
        self.addCleanup(p.stop)

    def reg(self):
        return FakeReg({("HKCU", S.RUN): {"Discord": r"C:\Users\me\AppData\Local\Discord\Update.exe --processStart Discord.exe",
                                          "Spotify": r"C:\Users\me\AppData\Roaming\Spotify\Spotify.exe /minimized"},
                        ("HKLM", S.RUN): {"SecurityHealth": r"%windir%\system32\SecurityHealthSystray.exe"},
                        ("HKCU", S.APPROVED + r"\Run"): {"Spotify": S.approved_bytes(False)}})

    def test_states_follow_task_managers_bytes(self):
        self.assertTrue(S.approved_state(None))
        self.assertTrue(S.approved_state(bytes([2]) + bytes(11)))
        self.assertTrue(S.approved_state(bytes([6]) + bytes(11)))
        self.assertFalse(S.approved_state(bytes([3]) + bytes(11)))
        self.assertEqual(len(S.approved_bytes(False)), 12)

    def test_list_turn_off_and_back_on(self):
        reg = self.reg()
        rows = {r["name"]: r for r in S.items(reg)}
        self.assertTrue(rows["Discord"]["enabled"])
        self.assertFalse(rows["Spotify"]["enabled"])
        self.assertFalse(rows["SecurityHealth"]["changeable"])
        self.assertIn("checked", S.set_enabled("discord", False, reg))
        self.assertFalse({r["name"]: r for r in S.items(reg)}["Discord"]["enabled"])
        self.assertIn("Discord", reg.data[("HKCU", S.RUN)])                              # nothing deleted
        self.assertIn("checked", S.set_enabled("Discord", True, reg))
        self.assertIn("already on", S.set_enabled("Discord", True, reg))
        with self.assertRaises(PermissionError):
            S.set_enabled("SecurityHealth", False, reg)                                  # all-users item: needs admin, refused
        with self.assertRaises(ValueError):
            S.set_enabled("nothing-like-this", False, reg)
        self.assertIn("2 of 3 startup items are on", S.report(reg))


@unittest.skipUnless(WIN, "real Windows registry (HKCU only; removed afterwards)")
class RealStartupRegistry(unittest.TestCase):
    NAME = f"PakmanStartupTest{os.getpid()}"

    def setUp(self):
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, S.RUN, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, self.NAME, 0, winreg.REG_SZ, r"C:\Windows\System32\notepad.exe")

    def tearDown(self):
        import winreg
        for path in (S.RUN, S.APPROVED + r"\Run"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, self.NAME)
            except OSError:
                pass

    def test_off_and_on_through_startup_approved(self):
        rows = {r["name"]: r for r in S.items()}
        self.assertTrue(rows[self.NAME]["enabled"])
        S.set_enabled(self.NAME, False)
        self.assertFalse({r["name"]: r for r in S.items()}[self.NAME]["enabled"])
        S.set_enabled(self.NAME, True)
        self.assertTrue({r["name"]: r for r in S.items()}[self.NAME]["enabled"])


if __name__ == "__main__":
    unittest.main()
