"""Event-log review (blueprint 427): each kind of trouble is explained in plain words; the real logs are read on Windows."""
import os
import unittest

from pacman_ai.winapp import eventlog as E


def ev(i, prov, log="System", p=(), t="2026-12-16T10:00:00"):
    return {"id": i, "provider": prov, "log": log, "p": list(p), "time": t}


class Explain(unittest.TestCase):
    def test_nothing_worrying(self):
        self.assertIn("Nothing worrying", E.explain([ev(6005, "EventLog")]))

    def test_each_kind(self):
        out = E.explain([ev(1001, "Microsoft-Windows-WER-SystemErrorReporting"), ev(41, "Microsoft-Windows-Kernel-Power"),
                         ev(1000, "Application Error", "Application", ["chrome.exe"]), ev(1000, "Application Error", "Application", ["chrome.exe"]),
                         ev(1002, "Application Hang", "Application", ["Discord.exe"]), ev(153, "disk"),
                         ev(20, "Microsoft-Windows-WindowsUpdateClient")])
        for part in ("1 blue screen", "turned off without shutting down", "chrome.exe (2x)", "Discord.exe (1x)", "disk/storage error",
                     "Windows Update install(s) failed"):
            self.assertIn(part, out)

    def test_planned_restart_is_not_a_crash(self):
        out = E.explain([ev(1074, "User32", p=["C:\\Windows\\System32\\TrustedInstaller.exe"])])
        self.assertIn("planned", out)
        self.assertNotIn("blue screen", out)


@unittest.skipUnless(os.name == "nt", "reads this Windows PC's real event logs")
class RealLogs(unittest.TestCase):
    def test_reads_the_logs(self):
        out = E.review(7)
        self.assertTrue(out.startswith(("From Windows' event logs", "Nothing worrying")), out)


if __name__ == "__main__":
    unittest.main()
