"""Network diagnosis (blueprint 395/396): each failing layer gives the right plain cause; the real gather runs on Windows."""
import os
import unittest

from pacman_ai.winapp import netdiag as N

UP = {"name": "Wi-Fi", "ipv4": ["192.168.1.20"], "gateway": ["192.168.1.1"], "dns": ["192.168.1.1"], "speed": "300 Mbps"}
GOOD = {"adapters": [UP], "down": [], "wifi": {"ssid": "Home", "signal": 80}, "gateway_ms": 3, "dns_ok": True, "dns_ms": 20,
        "internet_ok": True, "internet_ms": 15, "ncsi": True}


class Diagnose(unittest.TestCase):
    def d(self, **over):
        return N.diagnose({**GOOD, **over})

    def test_each_layer(self):
        self.assertTrue(self.d()["ok"])
        self.assertIn("isn't connected to any network", self.d(adapters=[], down=["Ethernet"])["cause"])
        self.assertIn("DHCP", self.d(adapters=[{**UP, "gateway": [], "ipv4": ["169.254.3.4"]}])["cause"])
        self.assertIn("can't reach your router", self.d(gateway_ms=-1, internet_ok=False, dns_ok=False)["cause"])
        self.assertIn("internet provider", self.d(internet_ok=False, dns_ok=False)["cause"])
        self.assertIn("DNS", self.d(dns_ok=False)["cause"])
        self.assertIn("sign in", self.d(ncsi=False)["cause"])
        self.assertTrue(self.d(gateway_ms=-1)["ok"])                       # many routers ignore ping: internet fine = fine
        self.assertIn("weak", self.d(wifi={"ssid": "x", "signal": 20}, dns_ok=False)["fix"])
        self.assertIn("slow", self.d(dns_ms=1500)["cause"])

    def test_wifi_parser(self):
        txt = "    Name                   : Wi-Fi\n    State                  : connected\n    SSID                   : Home 5G\n    Signal                 : 76%\n"
        self.assertEqual(N.parse_wlan(txt), {"ssid": "Home 5G", "signal": 76})
        self.assertIsNone(N.parse_wlan("    State                  : disconnected\n"))


@unittest.skipUnless(os.name == "nt", "reads this Windows PC's real network")
class RealNetwork(unittest.TestCase):
    def test_runner_is_online_and_explained(self):
        f = N.gather()
        self.assertTrue(f["adapters"], f)
        out = N.report(f)
        self.assertIn("Checks:", out)
        self.assertTrue(N.diagnose(f)["ok"], out)                         # the CI runner has internet


if __name__ == "__main__":
    unittest.main()


class WifiParserLanguages(unittest.TestCase):
    """netsh's labels are translated; the parser reads the SSID line and the one percentage value instead."""

    def test_german(self):
        txt = ("    Name                   : WLAN\n    Status                 : Verbunden\n    SSID                   : Café Gäste\n"
               "    AP BSSID               : 11:22:33:44:55:66\n    Kanal                  : 36\n    Signal                 : 81 %\n")
        self.assertEqual(N.parse_wlan(txt), {"ssid": "Café Gäste", "signal": 81})

    def test_french_signal_label(self):
        txt = "    Nom                    : Wi-Fi\n    État                   : connecté\n    SSID                   : Maison\n    Signal                 : 64%\n"
        self.assertEqual(N.parse_wlan(txt), {"ssid": "Maison", "signal": 64})

    def test_disconnected_in_any_language(self):
        self.assertIsNone(N.parse_wlan("    Name : WLAN\n    Status : Getrennt\n    Radiostatus : Hardware Ein\n"))
        self.assertIsNone(N.parse_wlan(""))

    def test_bssid_is_not_the_ssid(self):
        self.assertIsNone(N.parse_wlan("    State : connected\n    BSSID : 11:22:33:44:55:66\n"))
