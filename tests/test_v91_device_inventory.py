"""Tests for the safe, read-only Windows hardware inventory."""
import json
import subprocess
import unittest
from unittest import mock

from pacman_ai.winapp import device_inventory as di


class DeviceInventory(unittest.TestCase):
    def test_non_windows_is_reported_as_unsupported_without_running_powershell(self):
        with mock.patch.object(di.os, "name", "posix"), mock.patch.object(di.subprocess, "run") as run:
            result = di.inventory()
        self.assertFalse(result["supported"])
        self.assertEqual(result["platform"], "non-windows")
        run.assert_not_called()

    def test_windows_inventory_parses_each_device_category(self):
        payload = {
            "displays": [{"name": "Display", "width": 1920, "height": 1080}],
            "printers": [{"name": "Printer", "status": "Normal"}],
            "cameras": [{"name": "Camera", "status": "OK"}],
            "bluetooth": [{"name": "Headphones", "status": "OK"}],
            "storage": [{"drive": "C", "size_bytes": 1000, "free_bytes": 400}],
            "errors": {"printers": "optional service unavailable"},
        }
        calls = []
        def runner(args, **kwargs):
            calls.append((args, kwargs))
            return subprocess.CompletedProcess(args, 0, json.dumps(payload), "")
        with mock.patch.object(di.os, "name", "nt"):
            result = di.inventory(runner=runner)
        self.assertTrue(result["supported"])
        self.assertEqual(result["platform"], "windows")
        for key in ("displays", "printers", "cameras", "bluetooth", "storage"):
            self.assertEqual(result[key], payload[key])
        self.assertIn("printers", result["errors"])
        self.assertEqual(len(calls), 1)
        self.assertIn("Get-Volume", calls[0][0][-1])
        self.assertEqual(calls[0][1]["timeout"], 25)

    def test_singleton_and_empty_sections_are_normalized(self):
        raw = {"displays": {"name": "one"}, "printers": None, "cameras": [],
               "bluetooth": [], "storage": [], "errors": {}}
        with mock.patch.object(di.os, "name", "nt"):
            result = di.inventory(runner=lambda *a, **k: subprocess.CompletedProcess([], 0, json.dumps(raw), ""))
        self.assertEqual(result["displays"], [{"name": "one"}])
        self.assertEqual(result["printers"], [])

    def test_failed_powershell_query_returns_partial_safe_shape(self):
        with mock.patch.object(di.os, "name", "nt"):
            result = di.inventory(runner=lambda *a, **k: subprocess.CompletedProcess([], 1, "", "denied"))
        self.assertTrue(result["supported"])
        self.assertEqual(result["storage"], [])
        self.assertIn("inventory", result["errors"])
        self.assertNotIn("serial", json.dumps(result).lower())


if __name__ == "__main__":
    unittest.main()
