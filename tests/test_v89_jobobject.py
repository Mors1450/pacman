import os
import sys
import time
import unittest

from base import PMCase
from pacman_ai.winapp import jobobject as J


class Settings(unittest.TestCase):
    def test_limits_handed_to_windows(self):
        ext, ui = J.settings(256, 4)
        f = ext.BasicLimitInformation.LimitFlags
        for flag in (J.LIMIT_KILL_ON_JOB_CLOSE, J.LIMIT_ACTIVE_PROCESS, J.LIMIT_PROCESS_MEMORY, J.LIMIT_JOB_MEMORY, J.LIMIT_DIE_ON_UNHANDLED_EXCEPTION):
            self.assertTrue(f & flag, hex(flag))
        self.assertEqual(ext.ProcessMemoryLimit, 256 * 1024 * 1024)
        self.assertEqual(ext.BasicLimitInformation.ActiveProcessLimit, 4)
        self.assertEqual(ui.UIRestrictionsClass, 0xFF)                       # clipboard, desktop, shutdown, settings, handles, atoms
        ext, _ = J.settings(None, 0)
        self.assertFalse(ext.BasicLimitInformation.LimitFlags & J.LIMIT_PROCESS_MEMORY)
        self.assertEqual(ext.BasicLimitInformation.ActiveProcessLimit, 1)

    def test_sandbox_refuses_to_run_unconfined(self):
        """If Windows won't take the process into the job, the code is stopped, not run without limits (fake job: labelled mock)."""
        from unittest import mock
        from pacman_ai.dev import sandbox

        class Refuse:
            closed = False

            def add(self, proc):
                raise OSError(5, "Access is denied")

            def close(self):
                Refuse.closed = True
        with mock.patch.object(sandbox, "_job", lambda mem_mb: Refuse()):
            r = sandbox.Sandbox().run([sys.executable, "-c", "import time; time.sleep(30); print('ran')"], timeout=20)
        self.assertEqual(r.rc, -1)
        self.assertIn("not run unconfined", r.stderr)
        self.assertNotIn("ran", r.stdout)
        self.assertTrue(Refuse.closed)


@unittest.skipUnless(os.name == "nt", "real Windows job objects (Unit-Windows evidence)")
class RealJob(PMCase):
    def test_memory_cap_is_enforced(self):
        app = self.make_app()
        r = app.sandbox.run([sys.executable, "-c", "b = bytearray(600 * 1024 * 1024); print('allocated')"], timeout=60, mem_mb=200)
        self.assertNotIn("allocated", r.stdout)
        self.assertIn("MemoryError", r.stderr)
        ok = app.sandbox.run([sys.executable, "-c", "b = bytearray(20 * 1024 * 1024); print('allocated')"], timeout=60, mem_mb=200)
        self.assertIn("allocated", ok.stdout)

    def test_clipboard_is_blocked(self):
        code = ("import ctypes\n"
                "u, k = ctypes.windll.user32, ctypes.windll.kernel32\n"
                "u.SetClipboardData.restype = k.GlobalAlloc.restype = ctypes.c_void_p\n"
                "u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]\n"
                "if not u.OpenClipboard(None):\n    print('blocked')\nelse:\n"
                "    u.EmptyClipboard()\n"
                "    h = k.GlobalAlloc(0x42, 8)\n"
                "    ok = u.SetClipboardData(13, h)\n"
                "    u.CloseClipboard()\n"
                "    print('wrote' if ok else 'blocked')\n")
        r = self.make_app().sandbox.run([sys.executable, "-c", code], timeout=60)
        self.assertIn("blocked", r.stdout, r.stderr)

    def test_leftover_grandchild_is_ended(self):
        import subprocess
        from pacman_ai import compat
        code = ("import subprocess, sys\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                "print(p.pid)\n")
        r = self.make_app().sandbox.run([sys.executable, "-c", code], timeout=60)
        pid = int(r.stdout.strip().splitlines()[-1])
        for _ in range(50):
            if not compat.pid_alive(pid):
                break
            time.sleep(0.1)
        self.assertFalse(compat.pid_alive(pid))
        self.assertIsNotNone(subprocess)
