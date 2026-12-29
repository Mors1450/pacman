"""The slow-PC check measures the REAL machine (CI-Windows; skipped elsewhere): a process made busy on purpose is named."""
import os
import subprocess
import sys
import time
import unittest

from base import PMCase


@unittest.skipUnless(os.name == "nt", "real Windows")
class RealSlowCheck(PMCase):
    def test_measures_this_pc_and_names_a_busy_process(self):
        from pacman_ai.computer import slowcheck
        n = os.cpu_count() or 1
        burners = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(n)]
        try:
            time.sleep(2)
            out = self.make_app().registry.get("pc.slow").fn()
        finally:
            for b in burners:
                b.kill()
        print("\nREAL PC SLOW CHECK:\n" + out.encode("ascii", "replace").decode())
        self.assertIn("measured now: processor", out)
        self.assertIn("python", out.lower())                       # the busy process we started is named
        self.assertIn("slowing it down", out)
        self.assertTrue(slowcheck.measure(sample_secs=0.5))          # and a plain run works too


if __name__ == "__main__":
    unittest.main()
