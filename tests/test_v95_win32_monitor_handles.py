import ctypes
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
        )

    def test_handle_apis_use_pointer_sized_types(self):
        handle = 0x1234567887654321
        api = self._api(handle)
        with mock.patch.object(monitor_win.ctypes, "WinDLL", return_value=api, create=True):
            self.assertEqual(monitor_win._walk(), [])
            self.assertEqual(api.CloseHandle.calls[0][0], handle)
            self.assertEqual(monitor_win._exe_path(4321), "")
            self.assertEqual(api.CloseHandle.calls[1][0], handle)
            self.assertEqual(monitor_win._cpu_ticks(4321), 0)
            self.assertEqual(api.CloseHandle.calls[2][0], handle)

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


if __name__ == "__main__":
    unittest.main()
