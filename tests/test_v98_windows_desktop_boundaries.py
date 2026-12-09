"""The desktop clipboard and screenshot integrations are Windows-only runtime boundaries."""
from __future__ import annotations

import types
import unittest
from unittest.mock import patch

from pacman_ai.computer import clipboard, screenshot


class WindowsDesktopBoundaryTests(unittest.TestCase):
    def test_clipboard_operations_reject_non_windows_runtime(self):
        platform = types.SimpleNamespace(name="posix")
        with patch.object(clipboard, "os", platform):
            for operation in (
                lambda: clipboard.get(),
                lambda: clipboard.selection(),
                lambda: clipboard.set("text"),
                lambda: clipboard.idle_seconds(),
            ):
                with self.assertRaisesRegex(RuntimeError, "Windows 10/11 only"):
                    operation()

    def test_screenshot_rejects_non_windows_runtime(self):
        platform = types.SimpleNamespace(name="posix")
        with patch.object(screenshot, "os", platform):
            with self.assertRaisesRegex(RuntimeError, "Windows 10/11 only"):
                screenshot.capture()


if __name__ == "__main__":
    unittest.main()
