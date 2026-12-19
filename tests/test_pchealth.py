"""Read-only PC checks (blueprint 391/393/394/404/405): wording for every state; the real checks run on Windows CI."""
import os
import unittest

from pacman_ai.winapp import pchealth as H


class Battery(unittest.TestCase):
    def test_desktop(self):
        self.assertIn("no battery", H.explain_battery(None, None, "Balanced"))

    def test_worn_laptop_on_high_performance(self):
        out = H.explain_battery((25000, 50000, 900), {"percent": 40, "status": "on battery"}, "High performance")
        self.assertIn("50% of its original capacity", out)
        self.assertIn("900 charge cycles", out)
        self.assertIn("uses more battery", out)

    def test_scheme_parse_any_language(self):
        self.assertEqual(H.parse_scheme("Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)"), "Balanced")
        self.assertEqual(H.parse_scheme("GUID du mode de gestion : 381b4222-f694-41f0-9685-ff5bb260df2e  (Utilisation normale)"),
                         "Utilisation normale")
        self.assertEqual(H.parse_scheme("garbage"), "")


def svc(name, state="Running", mode="Auto", exit=0, display=None):
    return {"name": name, "display": display or name, "state": state, "mode": mode, "exit": exit}


class Services(unittest.TestCase):
    def test_all_fine(self):
        self.assertIn("look fine", H.explain_services([svc("Audiosrv"), svc("gupdate", "Stopped", exit=1077)]))

    def test_sound_service_stopped_and_failed_auto(self):
        out = H.explain_services([svc("Audiosrv", "Stopped", display="Windows Audio"), svc("Foo", "Stopped", exit=1067)])
        self.assertIn("Windows Audio (Audiosrv) is NOT running - this breaks sound", out)
        self.assertIn("Foo (Foo) should start automatically but stopped with error 1067", out)
        self.assertIn("approval", out)

    def test_disabled_important(self):
        self.assertIn("disabled", H.explain_services([svc("Dnscache", "Stopped", "Disabled", display="DNS Client")]))

    def test_lookup(self):
        out = H.explain_services([svc("Spooler", "Stopped", "Manual", display="Print Spooler")], "print")
        self.assertIn("Print Spooler (Spooler): stopped, starts manual", out)
        self.assertIn("No Windows service matches", H.explain_services([], "zzz"))


class Updates(unittest.TestCase):
    def test_fine(self):
        out = H.explain_updates({"history": [{"title": "KB1", "date": "2026-12-10", "result": 2}]}, today="2026-12-17")
        self.assertTrue(out.startswith("Windows Update looks fine"))
        self.assertIn("2026-12-10", out)

    def test_failed_with_known_code_and_reboot(self):
        out = H.explain_updates({"reboot": True, "history": [
            {"title": "2026-12 Cumulative Update", "date": "2026-12-12", "result": 4, "hresult": "0x80070070"},
            {"title": "KB0", "date": "2026-09-01", "result": 2}]}, today="2026-12-17")
        self.assertIn("FAILED on 2026-12-12", out)
        self.assertIn("drive is too full", out)
        self.assertIn("restart is waiting", out)
        self.assertIn("days ago - that's long", out)

    def test_failure_fixed_later_is_not_reported(self):
        out = H.explain_updates({"history": [{"title": "KB9", "date": "2026-12-01", "result": 4, "hresult": "0x80240034"},
                                             {"title": "KB9", "date": "2026-12-02", "result": 2}]}, today="2026-12-17")
        self.assertNotIn("FAILED", out)

    def test_disabled_and_paused(self):
        out = H.explain_updates({"wu_mode": "Disabled", "paused_until": "2027-01-05T00:00:00Z", "history": []}, today="2026-12-17")
        self.assertIn("DISABLED", out)
        self.assertIn("paused until 2027-01-05", out)


@unittest.skipUnless(os.name == "nt", "reads this Windows PC's real state")
class RealChecks(unittest.TestCase):
    def test_services_updates_battery_checkup(self):
        self.assertRegex(H.services_report(), r"^(Windows services look fine|Windows services:)")
        self.assertIn("No Windows service matches", H.services_report("zz-no-such-service-zz"))
        self.assertIn("Event Log", H.services_report("eventlog"))
        self.assertIn("Power plan:", H.battery_report())
        out = H.health_check()                                              # includes the real Windows Update read
        self.assertRegex(out, r"\[Updates\]\nWindows Update")
        for part in ("[Updates]", "[Services]", "[Battery & power]", "[Crashes & errors]"):
            self.assertIn(part, out)


if __name__ == "__main__":
    unittest.main()
