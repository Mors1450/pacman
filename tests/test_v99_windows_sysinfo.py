"""Windows system telemetry reports real counters and honest unsupported values."""
from __future__ import annotations

import types
import unittest
from unittest.mock import patch

from pacman_ai import compat
from pacman_ai.computer import sysinfo


class WindowsSystemInfoTests(unittest.TestCase):
    def test_windows_network_counters_and_battery_are_native(self):
        with patch.object(sysinfo, "net_bytes", return_value=(1200, 3400)):          # iphlpapi reader (byte layout tested in test_v89_sysinfo_win)
            self.assertEqual(sysinfo.SystemSampler._net_now(), (1200, 3400))
        self.assertEqual(sysinfo.parse_power(1, 8, 76), {"percent": 76, "status": "charging"})
        self.assertIsNone(sysinfo.temperature())

    def test_windows_sample_uses_system_drive_and_does_not_fake_load_average(self):
        fake = types.SimpleNamespace(
            swap_memory=lambda: types.SimpleNamespace(total=1000, free=400),
        )
        disk = types.SimpleNamespace(total=10000, used=6000, free=4000)
        sampler = sysinfo.SystemSampler()
        with (
            patch.object(compat, "IS_WIN", True),
            patch.object(sysinfo, "_psutil", return_value=fake),
            patch.object(sysinfo, "meminfo", return_value={"MemTotal": 8000, "MemAvailable": 3000}),
            patch.object(sysinfo, "uptime", return_value=123),
            patch.object(sysinfo, "temperature", return_value=None),
            patch.object(sysinfo, "battery", return_value=None),
            patch.object(sysinfo.SystemSampler, "_cpu_now", return_value=(100, 40)),
            patch.object(sysinfo.SystemSampler, "_net_now", return_value=(500, 700)),
            patch.object(sysinfo.shutil, "disk_usage", return_value=disk) as usage,
            patch.dict("os.environ", {"SystemDrive": "D:"}, clear=False),
        ):
            sample = sampler.sample()
        usage.assert_called_once_with("D:" + chr(92))
        self.assertIsNone(sample["load"])
        self.assertEqual(sample["swap_pct"], 60.0)
        self.assertEqual(sample["disk_pct"], 60.0)
        self.assertEqual(sample["rx_bps"], 0.0)

    def test_windows_report_does_not_display_fake_load_average(self):
        sample = {
            "uptime": 60, "load": None, "cores": 8, "cpu": 12,
            "mem_pct": 25, "mem_used": 250, "mem_total": 1000,
            "swap_pct": 0, "disk_pct": 50, "disk_free": 500,
            "temp": None, "battery": None,
        }
        with patch.object(compat, "IS_WIN", True):
            report = sysinfo.info_text(sample)
        self.assertIn("load n/a", report)
        self.assertIn("Disk:", report)
        self.assertNotIn("Disk /:", report)


if __name__ == "__main__":
    unittest.main()
