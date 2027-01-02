"""'Why isn't my Bluetooth working?' (blueprint 397): one plain answer per state; the real read runs on Windows CI."""
import os
import unittest

from pacman_ai.winapp import btdiag as B

OK = {"radio": "On", "service": "Running", "service_mode": "Manual", "problems": []}


class Diagnose(unittest.TestCase):
    def test_fine(self):
        self.assertTrue(B.diagnose(OK).startswith("Bluetooth looks fine"))

    def test_no_adapter(self):
        self.assertIn("no Bluetooth adapter", B.diagnose(dict(OK, radio="none")))

    def test_radio_off_service_disabled_driver_problem(self):
        out = B.diagnose(dict(OK, radio="Off", service="Stopped", service_mode="Disabled",
                              problems=[{"name": "Intel(R) Wireless Bluetooth(R)", "code": 43}, {"name": "Old headset", "code": 45}]))
        self.assertIn("switched OFF", out)
        self.assertIn("isn't running and is set to Disabled", out)
        self.assertIn("'Intel(R) Wireless Bluetooth(R)' was stopped by Windows", out)
        self.assertIn("For driver problems", out)
        self.assertNotIn("Old headset", out)                      # 45 = just not connected, not a fault

    def test_disabled_adapter(self):
        self.assertIn("DISABLED", B.diagnose(dict(OK, radio="Disabled")))


@unittest.skipUnless(os.name == "nt", "reads this Windows PC's real Bluetooth state")
class Real(unittest.TestCase):
    def test_reads_windows(self):
        self.assertRegex(B.report(), r"^(Bluetooth looks fine|Bluetooth:|This PC has no Bluetooth adapter)")


if __name__ == "__main__":
    unittest.main()
