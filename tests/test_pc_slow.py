"""'Is my computer running slow?': findings from measured numbers, worst first, each with what to do; nothing is changed.
Numbers here are made up (pure function); the real measurement is tests/test_pc_slow_win.py (CI-Windows)."""
import unittest

from pacman_ai.computer import slowcheck as S
from pacman_ai.core import offline

GB = 1024 ** 3


class Diagnose(unittest.TestCase):
    def test_a_busy_full_machine(self):
        procs = [{"name": "chrome.exe", "cpu": 61, "rss": 3 * GB}, {"name": "MsMpEng.exe", "cpu": 27, "rss": GB // 2},
                 {"name": "notepad.exe", "cpu": 0.1, "rss": GB // 50}]
        f = S.diagnose(procs, 16 * GB, int(0.6 * GB), 500 * GB, 8 * GB, 12 * 86400, {"percent": 40, "status": "on battery"}, 15)
        text = S.report(f, "measured now: ...")
        self.assertTrue(text.startswith("Yes - here's what's slowing it down:"))
        self.assertIn("processor is 88% busy - mostly chrome.exe (61%), MsMpEng.exe (27%)", text)
        self.assertIn("say 'close chrome'", text)
        self.assertIn("Memory is 96% full", text)\n        self.assertIn("may need to page memory to disk under load", text)
        self.assertIn("nearly full (8.0 GB free", text)
        self.assertIn("hasn't restarted in 12 days", text)
        self.assertIn("running on battery", text)
        self.assertIn("15 apps start with Windows", text)
        self.assertEqual([s for s, _t in f], sorted((s for s, _t in f), reverse=True))      # worst first

    def test_high_memory_without_process_details_does_not_claim_a_swap_is_happening(self):
        findings = S.diagnose([], 16 * GB, GB, 500 * GB, 200 * GB, 3600)
        message = S.report(findings, "measured now: ...")
        self.assertIn("may need to page memory to disk under load", message)
        self.assertNotIn("Biggest users:", message)
        self.assertNotIn("is swapping to disk", message)

    def test_a_healthy_machine_says_so(self):
        f = S.diagnose([{"name": "a.exe", "cpu": 3, "rss": GB}], 16 * GB, 10 * GB, 500 * GB, 300 * GB, 3600, None, 4)
        self.assertEqual(f, [])
        self.assertTrue(S.report(f, "measured now: x").startswith("Nothing is slowing it down right now."))

    def test_phrases(self):
        for q in ("is my computer running slow", "why is my pc so slow", "my laptop is really slow", "whats slowing down my computer",
                  "speed up my pc", "why is my computer laggy"):
            with self.subTest(q=q):
                self.assertEqual(offline.intent(q)["tool"], "pc.slow")
        self.assertEqual(offline.intent("why is my internet slow")["tool"], "net.diagnose")
        self.assertEqual(offline.intent("whats using all my cpu")["tool"], "system.processes")


if __name__ == "__main__":
    unittest.main()
