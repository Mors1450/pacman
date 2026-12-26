import ctypes
import os
import unittest
from ctypes import wintypes
from types import SimpleNamespace
from unittest import mock

from pacman_ai.security import monitor_win


class FakeCall:
    def __init__(self, result=0):
        self.result = result
        self.argtypes = None
        self.restype = None
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class Win32HandleDeclarations(unittest.TestCase):
    def _api(self, handle):
        return SimpleNamespace(
            CreateToolhelp32Snapshot=FakeCall(handle),
            Process32FirstW=FakeCall(0),
            Process32NextW=FakeCall(0),
            OpenProcess=FakeCall(handle),
            QueryFullProcessImageNameW=FakeCall(0),
            GetProcessTimes=FakeCall(0),
            CloseHandle=FakeCall(1),
            K32GetProcessMemoryInfo=FakeCall(0),
        )

    def test_handle_apis_use_pointer_sized_types(self):
        handle = 0x1234567887654321
        api = self._api(handle)
        with mock.patch.object(monitor_win.ctypes, "WinDLL", return_value=api, create=True):
            self.assertEqual(monitor_win._walk(), [])
            self.assertEqual(api.CloseHandle.calls[0][0], handle)
            self.assertEqual(monitor_win._info(monitor_win._kernel32(), 4321), ("", 0, 0))   # all calls refused -> honest zeros
            self.assertEqual(api.CloseHandle.calls[1][0], handle)
            self.assertEqual(api.OpenProcess.calls[0][2], 4321)

        self.assertEqual(ctypes.sizeof(wintypes.HANDLE), ctypes.sizeof(ctypes.c_void_p))
        self.assertIs(api.CreateToolhelp32Snapshot.restype, wintypes.HANDLE)
        self.assertIs(api.OpenProcess.restype, wintypes.HANDLE)
        self.assertEqual(api.CloseHandle.argtypes, [wintypes.HANDLE])
        self.assertEqual(api.OpenProcess.argtypes, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD])
        self.assertEqual(api.QueryFullProcessImageNameW.argtypes,
                         [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)])
        self.assertEqual(api.GetProcessTimes.argtypes,
                         [wintypes.HANDLE, ctypes.POINTER(monitor_win._FILETIME), ctypes.POINTER(monitor_win._FILETIME),
                          ctypes.POINTER(monitor_win._FILETIME), ctypes.POINTER(monitor_win._FILETIME)])
        self.assertEqual(api.K32GetProcessMemoryInfo.argtypes, [wintypes.HANDLE, ctypes.POINTER(monitor_win._PMC), wintypes.DWORD])

    def test_memory_counter_layout(self):
        # PROCESS_MEMORY_COUNTERS: two DWORDs then eight SIZE_Ts (72 bytes on 64-bit Windows)
        d, z = ctypes.sizeof(wintypes.DWORD), ctypes.sizeof(ctypes.c_size_t)
        self.assertEqual(monitor_win._PMC.WorkingSetSize.offset, 2 * d + z)
        if os.name == "nt" and z == 8:                                  # the real 64-bit Windows layout (Unit-Windows)
            self.assertEqual(ctypes.sizeof(monitor_win._PMC), 72)
            self.assertEqual(monitor_win._PMC.WorkingSetSize.offset, 16)

    @unittest.skipUnless(os.name == "nt", "reads this Windows PC's own process")
    def test_own_process_memory_is_real(self):
        procs, _t, _n = monitor_win.snapshot({}, 0)
        me = [p for p in procs if p["pid"] == os.getpid()]
        self.assertTrue(me and me[0]["rss"] > 1_000_000, me)              # python.exe uses more than 1 MB of working set


if __name__ == "__main__":
    unittest.main()
