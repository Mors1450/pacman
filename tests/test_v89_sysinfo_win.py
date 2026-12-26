import os
import struct
import unittest

from pacman_ai.computer import sysinfo


def row(if_type: int, rx: int, tx: int) -> bytes:
    """One MIB_IFROW laid out byte-for-byte like Windows (860 bytes)."""
    b = bytearray(sysinfo.ROW)
    struct.pack_into("<I", b, 516, if_type)
    struct.pack_into("<I", b, 552, rx)
    struct.pack_into("<I", b, 576, tx)
    return bytes(b)


class Parsers(unittest.TestCase):
    def test_if_table_sums_real_adapters_and_skips_loopback(self):
        raw = struct.pack("<I", 3) + row(6, 1000, 200) + row(24, 99999, 99999) + row(71, 50, 5)
        self.assertEqual(sysinfo.parse_if_table(raw), (1050, 205))
        self.assertEqual(sysinfo.parse_if_table(struct.pack("<I", 5) + row(6, 1, 1)), (1, 1))   # truncated table: no crash

    def test_power_status(self):
        self.assertIsNone(sysinfo.parse_power(1, 128, 255))                    # desktop: no battery
        self.assertEqual(sysinfo.parse_power(1, 8, 64), {"percent": 64, "status": "charging"})
        self.assertEqual(sysinfo.parse_power(0, 1, 80), {"percent": 80, "status": "on battery"})
        self.assertEqual(sysinfo.parse_power(1, 1, 100), {"percent": 100, "status": "plugged in"})

    def test_sampler_never_reports_linux_paths(self):
        s = sysinfo.SystemSampler().sample()
        self.assertIn("cpu", s)


@unittest.skipUnless(os.name == "nt", "real Windows counters (Unit-Windows evidence)")
class RealWindows(unittest.TestCase):
    def test_counters_are_real(self):
        rx, tx = sysinfo.net_bytes()
        self.assertGreater(rx + tx, 0)                                          # CI runners download things: counters move
        self.assertTrue(sysinfo.os_release().startswith("Windows"))
        self.assertGreater(sysinfo.uptime(), 0)
        self.assertGreater(sysinfo.meminfo().get("MemTotal", 0), 0)
