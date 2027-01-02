"""Application & game manager on REAL Windows (CI-Windows, desktop-acceptance job). No fakes:
- the real 'Installed apps' registry,
- the real Steam store API (network),
- a real winget install of a small package (jq), read back, then a real uninstall through Pakman's registry path, read back.
Skipped (with the reason printed) only when not on Windows, winget is missing, or the network is down - never silently passed."""
import os
import time
import unittest

from pacman_ai.winapp import appmgr as A

WIN = os.name == "nt"
PKG = "jqlang.jq"


@unittest.skipUnless(WIN, "Windows only")
class RealInventory(unittest.TestCase):
    def test_registry_lists_real_programs_with_versions(self):
        apps = A.registry_apps()
        self.assertGreater(len(apps), 10, [a.name for a in apps])
        named = [a for a in apps if a.version and a.publisher]
        self.assertGreater(len(named), 5)
        git = A.match_installed("git", apps)                           # the runner image ships Git for Windows
        self.assertTrue(git, "Git not found in installed apps")
        print("inventory:", len(apps), "programs; e.g.", "; ".join(a.label() for a in named[:5]))

    def test_steam_store_finds_cs2(self):
        try:
            hits = A.steam_search("cs2")
            det = A.steam_details("730")
        except OSError as e:
            self.skipTest(f"Steam store not reachable from this runner: {e}")
        self.assertEqual(hits[0]["appid"], "730", hits[:3])
        self.assertEqual(hits[0]["name"], "Counter-Strike 2")
        self.assertTrue(det["windows"])
        self.assertTrue(det["free"])
        self.assertGreater(det["storage_bytes"], 10 * 1024 ** 3, det.get("requirements"))
        plan = A.plan_install("cs2", inv=A.inventory())
        print("cs2 plan:", {k: plan.get(k) for k in ("source", "id", "name", "need_bytes", "free_bytes", "steam_installed", "blocker")})
        self.assertEqual((plan["source"], plan["id"]), ("steam", "730"))
        self.assertIn("Steam isn't installed", plan.get("blocker", ""))       # the runner has no Steam: honestly blocked


@unittest.skipUnless(WIN, "Windows only")
class RealWingetRoundTrip(unittest.TestCase):
    def setUp(self):
        if not A.winget_path():
            self.skipTest("winget is not installed on this runner")

    def test_install_read_back_uninstall_read_back(self):
        if A.winget_installed(PKG):
            A.winget(["uninstall", "--id", PKG, "--exact", "--silent", "--accept-source-agreements"], 300)
        plan = {"ok": True, "source": "winget", "id": PKG, "name": "jq"}
        out = A.install(plan, timeout=600)
        print("install:", out)
        self.assertIn("Installed jq", out)
        self.assertTrue(A.winget_installed(PKG))
        found = []
        for _ in range(10):                                             # Windows' installed-apps list, read independently
            found = [a for a in A.registry_apps() if "jq" == a.name.lower() or a.name.lower().startswith("jq ")]
            if found:
                break
            time.sleep(1)
        self.assertTrue(found, "jq not in the installed-apps registry after install")
        print("registry entry:", found[0].label(), found[0].hive, found[0].id)
        out = A.uninstall(found[0], verify_seconds=60)
        print("uninstall:", out)
        self.assertIn("checked: it's no longer", out)
        self.assertFalse(A.winget_installed(PKG))


if __name__ == "__main__":
    unittest.main()
