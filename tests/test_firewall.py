"""security.firewall: a quick, read-only firewall answer (readings faked for the logic; RealWindows reads the runner's firewall)."""
import json
import os
import unittest

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.security import scans

ALL_ON = {"profiles": [{"name": "Domain", "on": True, "inbound": "NotConfigured"}, {"name": "Private", "on": True, "inbound": "Block"},
                       {"name": "Public", "on": True, "inbound": "Block"}],
          "networks": [{"name": "HomeWiFi", "category": "Private", "alias": "Wi-Fi"}]}


class Describe(unittest.TestCase):
    def test_all_on(self):
        out = scans.describe_firewall(ALL_ON)
        self.assertTrue(out.startswith("Windows Firewall is on for every profile."))
        self.assertIn("Your network 'HomeWiFi' uses the Private profile: firewall ON.", out)
        self.assertIn("Public: on, blocks unexpected incoming connections", out)

    def test_off_for_the_network_youre_on(self):
        data = json.loads(json.dumps(ALL_ON))
        data["profiles"][2]["on"] = False
        data["networks"] = [{"name": "Cafe", "category": "Public"}]
        out = scans.describe_firewall(data)
        self.assertTrue(out.startswith("Windows Firewall is OFF for the network you're on (Cafe)"))
        self.assertIn("I didn't change anything", out)

    def test_off_elsewhere_and_numeric_categories(self):
        data = json.loads(json.dumps(ALL_ON))
        data["profiles"][0]["on"] = False
        data["networks"] = [{"name": "Home", "category": "1"}]              # older PowerShell gives the enum number
        out = scans.describe_firewall(data)
        self.assertIn("protects the network you're on, but it is off for: Domain", out)
        self.assertIn("uses the Private profile", out)

    def test_unreadable(self):
        self.assertIn("couldn't read Windows Firewall", scans.describe_firewall({}))
        self.assertEqual(scans.read_firewall(runner=lambda ps: "not json"), {})
        one = scans.read_firewall(runner=lambda ps: json.dumps({"profiles": {"name": "Public", "on": True}, "networks": None}))
        self.assertEqual((len(one["profiles"]), one["networks"]), (1, []))         # PowerShell's single-item quirk

    def test_routing_and_risk(self):
        for t in ("is my firewall on", "check whether my firewall is on", "check my firewall"):
            self.assertEqual(offline.intent(t)["tool"], "security.firewall", t)
        self.assertEqual(offline.intent("is defender on")["tool"], "security.scan")


class Registered(PMCase):
    def test_read_only(self):
        app = self.make_app()
        self.assertEqual(app.registry.get("security.firewall").risk, 0)


@unittest.skipUnless(os.name == "nt", "reads this Windows PC's real firewall")
class RealWindows(unittest.TestCase):
    def test_real_firewall(self):
        data = scans.read_firewall()
        out = scans.describe_firewall(data)
        print("\nREAL FIREWALL:\n" + out)
        self.assertEqual(sorted(p["name"] for p in data["profiles"]), ["Domain", "Private", "Public"])
        self.assertNotIn("couldn't read", out)


if __name__ == "__main__":
    unittest.main()
