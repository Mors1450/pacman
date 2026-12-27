"""'Check you can operate my PC': the self-test runs Pakman's real desktop capabilities against only its own temp files and
its own Notepad window. On Windows it must pass every check; elsewhere the tool says it's Windows-only."""
import os
import unittest

from base import PMCase

from pacman_ai.core import offline


class Wiring(PMCase):
    def test_routing_risk_and_off_windows(self):
        app = self.make_app()
        self.assertEqual(offline.intent("check you can operate my pc"), {"tool": "operator.selftest", "args": {}})
        t = app.registry.get("operator.selftest")
        self.assertEqual(t.risk, 2)
        if os.name != "nt":
            self.assertIn("Windows only", t.fn())


@unittest.skipUnless(os.name == "nt", "the real self-test on Windows")
class RealSelfTest(unittest.TestCase):
    def test_every_check_passes_and_cleans_up(self):
        from pacman_ai import paths
        from pacman_ai.winapp import opselftest as S
        res = S.run()
        text = S.describe(res)
        print("\n" + text)
        self.assertEqual([r["check"] for r in res], list(S.CHECKS))
        self.assertEqual([r for r in res if r["status"] != "passed"], [], text)
        self.assertEqual(list((paths.sub("selftest")).glob("op-*")), [])             # its temp folder is gone
