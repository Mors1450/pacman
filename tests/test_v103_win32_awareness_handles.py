import ctypes
import unittest
from ctypes import wintypes
from types import SimpleNamespace
from unittest import mock

from pacman_ai.winapp import awareness


class FakeCall:
    def __init__(self, result=0, callback=None):
        self.result = result
        self.callback = callback
        self.argtypes = None
        self.restype = None
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        if self.callback:
            return self.callback(*args)
        return self.result


class AwarenessWin32HandleTests(unittest.TestCase):
    def test_event_hook_and_shutdown_apis_have_explicit_handle_signatures(self):
        api = SimpleNamespace(
            SetWinEventHook=FakeCall(0x1234567887654321),
            UnhookWinEvent=FakeCall(1),
            GetMessageW=FakeCall(0),
            TranslateMessage=FakeCall(1),
            DispatchMessageW=FakeCall(0),
            GetCurrentThreadId=FakeCall(77),
            PostThreadMessageW=FakeCall(1),
        )
        callback_type = ctypes.CFUNCTYPE(None)
        awareness._configure_hook_apis(api, api, callback_type)
        awareness._configure_post_thread_message(api)

        self.assertEqual(api.SetWinEventHook.argtypes, [
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE, callback_type,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ])
        self.assertIs(api.SetWinEventHook.restype, wintypes.HANDLE)
        self.assertEqual(api.UnhookWinEvent.argtypes, [wintypes.HANDLE])
        self.assertIs(api.UnhookWinEvent.restype, wintypes.BOOL)
        self.assertEqual(api.GetMessageW.argtypes, [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
        ])
        self.assertEqual(api.GetCurrentThreadId.argtypes, [])
        self.assertIs(api.GetCurrentThreadId.restype, wintypes.DWORD)
        self.assertEqual(api.PostThreadMessageW.argtypes, [
            wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        ])
        self.assertIs(api.PostThreadMessageW.restype, wintypes.BOOL)


    def test_window_info_preserves_pointer_sized_handles_and_declares_signatures(self):
        hwnd = 0x1234567887654321
        process_handle = 0x2345678998765432

        def get_title(_hwnd, buffer, _capacity):
            buffer.value = "Pakman test window"
            return len(buffer.value)

        def get_pid(_hwnd, pid_ptr):
            pid_ptr._obj.value = 4321
            return 1

        def query_image(_handle, _flags, buffer, size_ptr):
            value = r"C:\\Program Files\\Example\\example.exe"
            buffer.value = value
            size_ptr._obj.value = len(value)
            return 1

        user32 = SimpleNamespace(
            GetWindowTextLengthW=FakeCall(len("Pakman test window")),
            GetWindowTextW=FakeCall(callback=get_title),
            GetWindowThreadProcessId=FakeCall(callback=get_pid),
            GetForegroundWindow=FakeCall(hwnd),
        )
        kernel32 = SimpleNamespace(
            OpenProcess=FakeCall(process_handle),
            QueryFullProcessImageNameW=FakeCall(callback=query_image),
            CloseHandle=FakeCall(1),
        )

        with mock.patch.object(awareness.ctypes, "WinDLL", side_effect=[user32, kernel32], create=True):
            result = awareness.window_info(hwnd)

        self.assertEqual(result, ("Pakman test window", "example.exe", 4321))
        self.assertEqual(user32.GetWindowTextLengthW.calls[0][0], hwnd)
        self.assertEqual(user32.GetWindowTextW.calls[0][0], hwnd)
        self.assertEqual(user32.GetWindowThreadProcessId.calls[0][0], hwnd)
        self.assertEqual(kernel32.CloseHandle.calls[0][0], process_handle)

        self.assertEqual(user32.GetWindowTextLengthW.argtypes, [wintypes.HWND])
        self.assertIs(user32.GetWindowTextLengthW.restype, ctypes.c_int)
        self.assertEqual(user32.GetWindowTextW.argtypes, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int])
        self.assertEqual(user32.GetWindowThreadProcessId.argtypes,
                         [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)])
        self.assertEqual(kernel32.OpenProcess.argtypes, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD])
        self.assertIs(kernel32.OpenProcess.restype, wintypes.HANDLE)
        self.assertEqual(kernel32.QueryFullProcessImageNameW.argtypes,
                         [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)])
        self.assertEqual(kernel32.CloseHandle.argtypes, [wintypes.HANDLE])
        self.assertEqual(ctypes.sizeof(wintypes.HWND), ctypes.sizeof(ctypes.c_void_p))
        self.assertEqual(ctypes.sizeof(wintypes.HANDLE), ctypes.sizeof(ctypes.c_void_p))


if __name__ == "__main__":
    unittest.main()
