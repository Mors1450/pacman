"""Application & game manager (winapp/appmgr.py) - unit tests.

Everything Windows/network-shaped here is a LABELLED FAKE: FakeReg (winreg), a fixture Steam library and Epic manifests in a
temp folder, FakeOpener (Steam store API) and fake_runner (winget). The real registry, Steam store API and winget are exercised
on CI-Windows in test_appmgr_win.py."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from pacman_ai.winapp import appmgr as A


class FakeReg:
    """FAKE winreg: {hive: {path: {subkey: {value: data}}}}."""
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = "HKLM", "HKCU"

    def __init__(self, tree, steam=None):
        self.tree, self.steam = tree, steam

    class K:
        def __init__(self, hive, path, node):
            self.hive, self.path, self.node = hive, path, node

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, parent, path):
        if isinstance(parent, FakeReg.K):
            node = parent.node.get(path)
            if node is None:
                raise OSError(path)
            return FakeReg.K(parent.hive, parent.path + "\\" + path, node)
        if path.endswith(r"Valve\Steam") and self.steam:
            return FakeReg.K(parent, path, {"SteamPath": self.steam, "InstallPath": self.steam})
        node = self.tree.get(parent, {}).get(path)
        if node is None:
            raise OSError(path)
        return FakeReg.K(parent, path, node)

    def EnumKey(self, key, i):
        keys = [k for k, v in key.node.items() if isinstance(v, dict)]
        if i >= len(keys):
            raise OSError
        return keys[i]

    def EnumValue(self, key, i):
        vals = [(k, v) for k, v in key.node.items() if not isinstance(v, dict)]
        if i >= len(vals):
            raise OSError
        return vals[i][0], vals[i][1], 1

    def QueryValueEx(self, key, name):
        if name not in key.node:
            raise OSError(name)
        return key.node[name], 1


UNINST = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
REG = {"HKLM": {UNINST: {
    "{AAAA-1111}": {"DisplayName": "Discord", "DisplayVersion": "1.0.9", "Publisher": "Discord Inc.", "EstimatedSize": 400_000,
                    "UninstallString": "MsiExec.exe /I{AAAA-1111}"},
    "Hidden": {"DisplayName": "VC Runtime bits", "SystemComponent": 1},
    "KB123": {"DisplayName": "Security Update for X", "ParentKeyName": "X"},
    "Steam App 730": {"DisplayName": "Counter-Strike 2", "UninstallString": "steam://uninstall/730"},
    "Notepad++": {"DisplayName": "Notepad++ (64-bit x64)", "DisplayVersion": "8.6", "UninstallString": '"C:\\Program Files\\Notepad++\\uninstall.exe" /S'},
}}, "HKCU": {UNINST: {"Spotify": {"DisplayName": "Spotify", "DisplayVersion": "1.2", "QuietUninstallString": '"C:\\Users\\u\\AppData\\Roaming\\Spotify\\Spotify.exe" /uninstall /silent'}}}}

ACF = '''"AppState"
{
\t"appid"\t\t"%s"
\t"name"\t\t"%s"
\t"StateFlags"\t\t"%s"
\t"installdir"\t\t"%s"
\t"SizeOnDisk"\t\t"%s"
\t"BytesToDownload"\t\t"%s"
\t"BytesDownloaded"\t\t"%s"
}'''


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.steam = Path(self.tmp, "Steam")
        lib2 = Path(self.tmp, "Games")
        (self.steam / "steamapps").mkdir(parents=True)
        (lib2 / "steamapps").mkdir(parents=True)
        (self.steam / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n'
            % (str(self.steam).replace("\\", "\\\\"), str(lib2).replace("\\", "\\\\")), encoding="utf-8")
        (self.steam / "steamapps" / "appmanifest_730.acf").write_text(ACF % ("730", "Counter-Strike 2", 4, "Counter-Strike Global Offensive", 35_000_000_000, 0, 0))
        (lib2 / "steamapps" / "appmanifest_1086940.acf").write_text(ACF % ("1086940", "Baldur's Gate 3", 1026, "Baldurs Gate 3", 0, 100_000, 25_000))
        (lib2 / "steamapps" / "appmanifest_228980.acf").write_text(ACF % ("228980", "Steamworks Common Redistributables", 4, "x", 1, 0, 0))
        self.epic = Path(self.tmp, "Manifests")
        self.epic.mkdir()
        (self.epic / "F.item").write_text(json.dumps({"DisplayName": "Fortnite", "AppName": "Fortnite", "InstallLocation": "D:\\Epic\\Fortnite",
                                                      "InstallSize": 30_000_000_000, "bIsIncompleteInstall": False}))
        self.reg = FakeReg(REG, steam=str(self.steam))

    def inv(self):
        return A.inventory(self.reg, self.steam, self.epic)


class Inventory(Fixture):
    def test_registry_skips_hidden_and_updates(self):
        names = [a.name for a in A.registry_apps(self.reg)]
        self.assertIn("Discord", names)
        self.assertIn("Spotify", names)
        self.assertNotIn("VC Runtime bits", names)
        self.assertNotIn("Security Update for X", names)
        d = next(a for a in A.registry_apps(self.reg) if a.name == "Discord")
        self.assertEqual((d.version, d.publisher, d.size_bytes, d.hive), ("1.0.9", "Discord Inc.", 400_000 * 1024, "HKLM"))

    def test_steam_libraries_and_states(self):
        games = {g.name: g for g in A.steam_games(self.steam)}
        self.assertEqual(set(games), {"Counter-Strike 2", "Baldur's Gate 3"})              # redistributables hidden
        self.assertEqual(games["Counter-Strike 2"].state, "installed")
        self.assertIn("downloading 25%", games["Baldur's Gate 3"].state)

    def test_inventory_merges_without_duplicates_and_matches_nicknames(self):
        inv = self.inv()
        self.assertEqual(sum(1 for a in inv if a.name == "Counter-Strike 2"), 1)          # Steam's registry copy dropped
        self.assertEqual(A.match_installed("cs2", inv)[0].source, "steam")
        self.assertEqual(A.match_installed("fortnite", inv)[0].source, "epic")
        self.assertEqual(A.match_installed("notepad++", inv)[0].name, "Notepad++ (64-bit x64)")
        self.assertEqual(A.match_installed("minecraft", inv), [])
        self.assertEqual(A.match_installed("", inv), [])

    def test_progress(self):
        self.assertIn("Baldur's Gate 3: downloading 25%", A.progress("", self.inv()))
        self.assertEqual(A.progress("", []), "I don't see a Steam library on this PC.")


class FakeOpener:
    """FAKE Steam store API responses keyed by URL fragment."""
    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, req, timeout=0):
        url = req.full_url
        self.urls.append(url)
        for frag, body in self.routes.items():
            if frag in url:
                return io.BytesIO(json.dumps(body).encode())
        raise OSError("no route " + url)


STEAM = FakeOpener({
    "storesearch": {"items": [{"id": 730, "name": "Counter-Strike 2", "price": None}, {"id": 10, "name": "Counter-Strike", "price": {"final": 999, "currency": "USD"}}]},
    "appdetails": {"730": {"success": True, "data": {"name": "Counter-Strike 2", "is_free": True, "platforms": {"windows": True}, "type": "game",
                                                     "pc_requirements": {"minimum": "<strong>Storage:</strong> 85 GB available space"}}}}})


def fake_runner(outputs):
    """FAKE subprocess.run for winget: returns scripted output per subcommand and records the argument lists."""
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        sub = argv[1]
        return SimpleNamespace(returncode=0, stdout=outputs.get(sub, ""), stderr="")
    run.calls = calls
    return run


WINGET_SEARCH = """   - \\ |
Name                 Id                    Version  Match       Source
-----------------------------------------------------------------------
Discord              Discord.Discord       1.0.9    Tag: chat   winget
Discord PTB          Discord.Discord.PTB   1.0.1                winget
"""


class Planning(Fixture):
    def test_cs2_resolves_to_steam_with_space_check(self):
        plan = A.plan_install("cs2", opener=STEAM, inv=[], steam_dir=self.steam, free_space=lambda p: 500 * 1024 ** 3)
        self.assertEqual((plan["source"], plan["id"], plan["name"]), ("steam", "730", "Counter-Strike 2"))
        self.assertEqual(plan["need_bytes"], 85 * 1024 ** 3)
        self.assertTrue(plan["space_ok"])
        self.assertNotIn("blocker", plan)
        self.assertIn("Steam app 730", A.install_preview(plan))

    def test_not_enough_space_or_no_steam_blocks(self):
        plan = A.plan_install("cs2", opener=STEAM, inv=[], steam_dir=self.steam, free_space=lambda p: 20 * 1024 ** 3)
        self.assertIn("Not enough space", plan["blocker"])
        self.assertTrue(A.install(plan).startswith("Not installing"))
        plan = A.plan_install("cs2", opener=STEAM, inv=[], steam_dir=None, free_space=lambda p: 900 * 1024 ** 3)
        plan2 = dict(plan)
        self.assertIn("Steam isn't installed", plan2.get("blocker", ""))

    def test_already_installed_is_not_reinstalled(self):
        plan = A.plan_install("cs2", opener=STEAM, inv=self.inv(), steam_dir=self.steam)
        self.assertFalse(plan["ok"])
        self.assertIn("already installed", plan["message"])

    def test_apps_use_winget_exact_ids(self):
        plan = A.plan_install("discord", inv=[], runner=fake_runner({}))
        self.assertEqual((plan["source"], plan["id"]), ("winget", "Discord.Discord"))
        self.assertIn("accepts that package's licence", A.install_preview(plan))

    def test_unknown_app_searches_winget_and_asks_when_unsure(self):
        run = fake_runner({"search": WINGET_SEARCH})
        plan = A.plan_install("disc", inv=[], runner=run, opener=FakeOpener({"storesearch": {"items": []}}))
        self.assertFalse(plan["ok"])
        self.assertIn("which one?", plan["message"])
        self.assertIn("--source", run.calls[0])
        rows = A.parse_winget_table(WINGET_SEARCH)
        self.assertEqual([r["id"] for r in rows], ["Discord.Discord", "Discord.Discord.PTB"])


class Doing(Fixture):
    def test_steam_install_and_uninstall_go_through_steam_with_numeric_ids(self):
        opened = []
        plan = A.plan_install("cs2", opener=STEAM, inv=[], steam_dir=self.steam, free_space=lambda p: 500 * 1024 ** 3)
        out = A.install(plan, opener_uri=opened.append)
        self.assertEqual(opened, ["steam://install/730"])
        self.assertIn("press Install there", out)
        self.assertRaises(ValueError, A.install, dict(plan, id="730; calc"), opener_uri=opened.append)
        cs = A.match_installed("cs2", self.inv())[0]
        A.uninstall(cs, opener_uri=opened.append)
        self.assertEqual(opened[-1], "steam://uninstall/730")
        self.assertIn("UNINSTALL Counter-Strike 2", A.uninstall_preview(cs))

    def test_winget_install_is_verified_not_assumed(self):
        run = fake_runner({"install": "Successfully installed"})
        plan = {"ok": True, "source": "winget", "id": "Discord.Discord", "name": "Discord"}
        out = A.install(plan, runner=run, verify=lambda pid, r: False)
        self.assertIn("did not finish", out)                                      # winget's own word is not proof
        self.assertEqual(run.calls[0][:6], ["winget", "install", "--id", "Discord.Discord", "--exact", "--source"])
        self.assertIn("Installed Discord", A.install(plan, runner=run, verify=lambda pid, r: True))

    def test_uninstall_commands(self):
        old = A.winget_path
        A.winget_path = lambda: ""
        try:
            apps = {a.name: a for a in A.registry_apps(self.reg)}
            self.assertEqual(A.uninstall_command(apps["Discord"]), ["msiexec.exe", "/x", "{AAAA-1111}", "/passive", "/norestart"])
            self.assertEqual(A.uninstall_command(apps["Notepad++ (64-bit x64)"]), ["C:\\Program Files\\Notepad++\\uninstall.exe", "/S"])
            self.assertEqual(A.uninstall_command(apps["Spotify"])[1:], ["/uninstall", "/silent"])      # quiet string preferred
        finally:
            A.winget_path = old
        A.winget_path = lambda: "C:\\winget.exe"
        try:
            self.assertEqual(A.uninstall_command(A.App("Discord", "registry", id="{AAAA-1111}"))[1:4], ["uninstall", "--product-code", "{AAAA-1111}"])
        finally:
            A.winget_path = old

    def test_registry_uninstall_verifies_it_is_gone(self):
        app = A.App("Discord", "registry", id="{AAAA-1111}", uninstall="MsiExec.exe /I{AAAA-1111}")
        run = fake_runner({})
        self.assertIn("checked: it's no longer", A.uninstall(app, runner=run, recheck=lambda: []))
        self.assertIn("still listed", A.uninstall(app, runner=run, recheck=lambda: [app], verify_seconds=0))

    def test_epic_is_honest(self):
        opened = []
        fn = A.match_installed("fortnite", self.inv())[0]
        out = A.uninstall(fn, opener_uri=opened.append)
        self.assertIn("Epic removes its games itself", out)
        self.assertTrue(opened[0].startswith("com.epicgames.launcher://"))


class Helpers(unittest.TestCase):
    def test_storage_and_names(self):
        self.assertEqual(A.storage_from_requirements("<li><strong>Storage:</strong> 150 GB available space</li>"), 150 * 1024 ** 3)
        self.assertEqual(A.storage_from_requirements("Hard Drive: 500 MB"), 500 * 1024 ** 2)
        self.assertEqual(A.storage_from_requirements("nothing"), 0)
        self.assertEqual(A.norm("Counter-Strike™ 2"), "counter-strike 2")
        self.assertEqual(A.norm("CS2"), "counter-strike 2")
        self.assertEqual(A.human(35_000_000_000), "32.6 GB")


class Routing(unittest.TestCase):
    def test_phrases(self):
        from pacman_ai.core.offline import intent
        self.assertEqual(intent("download cs2"), {"tool": "apps.install", "args": {"name": "cs2"}})
        self.assertEqual(intent("install vs code for me")["args"], {"name": "vs code"})
        self.assertEqual(intent("uninstall fortnite")["tool"], "apps.uninstall")
        self.assertEqual(intent("is discord installed")["tool"], "apps.installed")
        self.assertEqual(intent("how is the download going")["tool"], "apps.progress")
        for q in ("get the weather", "install it", "download this file", "install skill from https://x.y/z",
                  "download a picture of a lamborghini", "uninstall the skill 2", "delete reminder 3"):
            r = intent(q) or {}
            self.assertNotIn(r.get("tool"), ("apps.install", "apps.uninstall"), q)

    def test_delete_is_uninstall_only_for_installed_things(self):
        from pacman_ai.core import offline
        offline._INSTALLED_CACHE[:] = [10 ** 12, [A.App("Fortnite", "epic", id="Fortnite")]]   # FAKE inventory, fresh
        try:
            self.assertEqual(offline.intent("delete fortnite")["tool"], "apps.uninstall")
            self.assertNotEqual((offline.intent("delete minecraft") or {}).get("tool"), "apps.uninstall")   # not installed
            self.assertNotEqual((offline.intent("delete the report") or {}).get("tool"), "apps.uninstall")
        finally:
            offline._INSTALLED_CACHE[:] = [0.0, []]


if __name__ == "__main__":
    unittest.main()


class ToolsAskFirst(Fixture):
    """The real apps.* tools through the real registry and Guardian; only the lookups underneath are the fakes above."""
    def setUp(self):
        super().setUp()
        from base import PMCase
        self.case = PMCase()
        self.case.setUp()
        self.app = self.case.make_app()
        self.saved = (A.inventory, A.plan_install, A.open_uri)
        inv = self.inv()
        A.inventory = lambda *a, **k: inv
        A.plan_install = lambda q, **k: self.saved[1](q, opener=STEAM, inv=inv if q != "cs2" else [], steam_dir=self.steam,
                                                      free_space=lambda p: 500 * 1024 ** 3)
        self.opened = []
        A.open_uri = self.opened.append

    def tearDown(self):
        A.inventory, A.plan_install, A.open_uri = self.saved
        self.case.tearDown()
        self.case.doCleanups()

    def call(self, name, args, approve):
        from base import AlwaysYes
        from pacman_ai.ext.registry import CallContext

        class Rec(AlwaysYes):
            def request(s, req):
                s.requests.append(req)
                return approve
        ap = Rec()
        return self.app.registry.call(name, args, CallContext(ap, "user")), ap.requests

    def test_install_asks_with_the_exact_package_and_does_nothing_if_refused(self):
        r, asked = self.call("apps.install", {"name": "cs2"}, approve=False)
        self.assertEqual(len(asked), 1)
        self.assertIn("Steam app 730", asked[0].summary + " " + asked[0].reason)
        self.assertEqual(self.opened, [])                                             # refused: nothing opened
        r, asked = self.call("apps.install", {"name": "cs2"}, approve=True)
        self.assertEqual(self.opened, ["steam://install/730"])

    def test_uninstall_asks_and_an_unclear_name_removes_nothing(self):
        r, asked = self.call("apps.uninstall", {"name": "counter-strike 2"}, approve=True)
        self.assertIn("UNINSTALL Counter-Strike 2", asked[0].summary + " " + asked[0].reason)
        self.assertEqual(self.opened, ["steam://uninstall/730"])
        A.inventory = lambda *a, **k: [A.App("Fortnite", "epic", id="F1"), A.App("Fortnite Festival Tools", "registry", id="F2")]
        r, asked = self.call("apps.uninstall", {"name": "fortnite"}, approve=True)
        self.assertIn("UNINSTALL Fortnite", asked[0].summary + " " + asked[0].reason)    # exact name wins over the longer one
        A.inventory = lambda *a, **k: [A.App("Fortnite Creative", "registry", id="F3"), A.App("Fortnite Festival", "registry", id="F2")]
        r, asked = self.call("apps.uninstall", {"name": "fortnite"}, approve=True)
        self.assertEqual(asked, [])                                                   # two matches: it asks WHICH, removes nothing
        self.assertIn("which one?", r.output)
        r, asked = self.call("apps.uninstall", {"name": "minecraft"}, approve=True)
        self.assertEqual(asked, [])                                                   # not installed: nothing to approve, nothing done
        self.assertIn("can't find an installed app", r.output)

    def test_listing_risks_does_no_lookups(self):
        """The Capabilities page asks every tool for its risk with no arguments: no store search, no inventory read."""
        A.plan_install = lambda *a, **k: self.fail("looked something up")
        A.inventory = lambda *a, **k: self.fail("read the inventory")
        for name in ("apps.install", "apps.uninstall"):
            level, why = self.app.registry.get(name).risk({})
            self.assertEqual(level, 3, why)

    def test_preview_only_checks_do_no_lookups_but_still_ask(self):
        from pacman_ai.ext.registry import preview_only
        A.plan_install = lambda *a, **k: self.fail("looked something up")
        A.inventory = lambda *a, **k: self.fail("read the inventory")
        with preview_only():
            for name in ("apps.install", "apps.uninstall"):
                level, why = self.app.registry.get(name).risk({"name": "cs2"})
                self.assertEqual(level, 3, why)
                self.assertIn("cs2", why)

    def test_installed_listing(self):
        r, _ = self.call("apps.installed", {}, approve=True)
        self.assertIn("Games:", r.output)
        self.assertIn("Fortnite", r.output)
        r, _ = self.call("apps.installed", {"query": "cs2"}, approve=True)
        self.assertTrue(r.output.startswith("Yes: Counter-Strike 2"))
