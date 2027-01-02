import os
import tempfile
import unittest
from pathlib import Path

from pacman_ai.security import scans

HEALTHY = {"defender": {"av": True, "rtp": True, "sig_days": 1}, "firewall": [{"name": n, "on": True} for n in ("Domain", "Private", "Public")],
           "uac": {"lua": 1, "prompt": 5}, "rdp_on": False, "guest_on": False, "update_days": 6}


class Findings(unittest.TestCase):
    def test_a_healthy_pc_has_no_false_alarms(self):
        self.assertEqual(scans.findings(HEALTHY, [], (100, 50)), [])
        self.assertIn("no issues found", scans.format_audit([]))

    def test_each_problem_is_reported_with_a_windows_fix(self):
        bad = {"defender": {"av": True, "rtp": False, "sig_days": 12}, "firewall": [{"name": "Domain", "on": True}, {"name": "Public", "on": False}],
               "uac": {"lua": 0, "prompt": 0}, "rdp_on": True, "guest_on": True, "update_days": 120}
        f = scans.findings(bad, [{"lport": 3389, "proto": "tcp", "exposed": True, "process": "svchost"}], (100, 5))
        areas = {(x["sev"], x["area"]) for x in f}
        for want in (("high", "antivirus"), ("medium", "antivirus"), ("high", "firewall"), ("high", "uac"), ("info", "remote"),
                     ("medium", "accounts"), ("medium", "updates"), ("medium", "network"), ("medium", "system")):
            self.assertIn(want, areas)
        self.assertEqual(f[0]["sev"], "high")                                    # worst first
        text = scans.format_audit(f)
        for linux in ("apt ", "sudo", "systemctl", "ufw", "/etc/"):
            self.assertNotIn(linux, text)

    def test_other_antivirus_instead_of_defender_is_fine(self):
        s = dict(HEALTHY, defender={"av": False, "rtp": False, "sig_days": 0}, other_av=["Windows Defender", "Bitdefender Antivirus"])
        self.assertEqual([x for x in scans.findings(s) if x["area"] == "antivirus"], [])

    def test_unreadable_state_does_not_invent_problems(self):
        self.assertEqual(scans.findings({}), [])                                 # PowerShell failed: say nothing, not "firewall off"

    def test_ssh_keys_and_pakman_checks(self):
        d = Path(tempfile.mkdtemp())
        (d / "authorized_keys").write_text("ssh-ed25519 AAAA me\n# comment\n", encoding="utf-8")

        class Audit:
            def verify(self):
                return False, 3, "line 3 changed"
        f = scans.findings(HEALTHY, ssh_dir=d, audit=Audit())
        self.assertEqual([(x["sev"], x["area"]) for x in f], [("high", "pacman"), ("info", "ssh-keys")])


@unittest.skipUnless(os.name == "nt", "real Windows security readings (Unit-Windows evidence)")
class RealWindows(unittest.TestCase):
    def test_reads_defender_firewall_and_uac(self):
        s = scans.read_windows_state()
        self.assertIn("firewall", s)
        self.assertIn("uac", s)
        self.assertIsInstance(scans.format_audit(scans.quick_audit(state=s)), str)
