"""'What's on my network?' (blueprint 410-412): only this PC's private subnet, router/self/random-MAC tags, new-device
detection across scans, nicknames. The real neighbour table is read on Windows CI."""
import json
import os
import types
import unittest

from base import PMCase

from pacman_ai.winapp import lan as L

NETS = [{"alias": "Wi-Fi", "index": 7, "ip": "192.168.1.10", "prefix": 24, "gateway": "192.168.1.1", "mac": "AA-BB-CC-00-11-22"}]


def data(*neigh):
    return {"nets": NETS, "neighbors": [{"ip": ip, "mac": mac, "state": "Reachable", "index": 7} for ip, mac in neigh]}


class Pure(unittest.TestCase):
    def test_scope_is_only_our_private_subnet(self):
        found = L.devices(data(("192.168.1.1", "10-20-30-40-50-60"), ("192.168.1.55", "3A-11-22-33-44-55"),
                               ("192.168.1.255", "FF-FF-FF-FF-FF-FF"), ("224.0.0.251", "01-00-5E-00-00-FB"),
                               ("10.0.0.5", "00-11-22-33-44-55"), ("8.8.8.8", "00-11-22-33-44-66"), ("192.168.1.77", "00-00-00-00-00-00")))
        self.assertEqual([d["ip"] for d in found], ["192.168.1.1", "192.168.1.10", "192.168.1.55"])
        router, me, phone = found
        self.assertTrue(router["router"] and me["self"] and phone["random"])
        self.assertFalse(router["random"])

    def test_names_are_bounded_and_cleaned(self):
        names = L.resolve_names(["192.168.1.5", "192.168.1.6"], lookup=lambda ip: "tv\x07.lan" if ip.endswith("5") else (_ for _ in ()).throw(OSError()))
        self.assertEqual(names, {"192.168.1.5": "tv.lan"})


class Book(PMCase):
    def test_new_device_is_flagged_on_the_next_scan_and_nickname_sticks(self):
        app = self.make_app()
        book = L.LanBook(app.db)
        first = book.merge(L.devices(data(("192.168.1.1", "10-20-30-40-50-60"))), {}, now=1000)
        self.assertFalse(any(r["new"] for r in first))                            # the first scan is the baseline
        rows = book.merge(L.devices(data(("192.168.1.1", "10-20-30-40-50-60"), ("192.168.1.80", "00-11-22-AA-BB-CC"))),
                          {"192.168.1.80": "printer.lan"}, now=2000)
        self.assertEqual([r["ip"] for r in rows if r["new"]], ["192.168.1.80"])
        out = L.describe(rows, swept=False)
        self.assertIn("NEW - first time seen", out)
        self.assertIn("printer.lan", out)
        self.assertIn("say 'scan my network'", out)
        self.assertIn("is now called 'Office printer'", book.nickname("192.168.1.80", "Office printer"))
        again = book.merge(L.devices(data(("192.168.1.80", "00-11-22-AA-BB-CC"))), {}, now=3000)
        self.assertIn("Office printer", L.describe(again, swept=True))
        self.assertIn("haven't seen", book.nickname("192.168.1.99", "x"))

    def test_scan_with_a_labelled_fake_powershell(self):
        app = self.make_app()
        out = json.dumps(data(("192.168.1.1", "10-20-30-40-50-60")))
        fake = lambda *a, **k: types.SimpleNamespace(stdout=out, stderr="", returncode=0)   # MOCK PowerShell
        if os.name != "nt":
            from pacman_ai.winapp import winps
            self.addCleanup(setattr, winps, "argv_for", winps.argv_for)
            winps.argv_for = lambda s: ["powershell"]
        text = L.scan(app, False, runner=fake, lookup=lambda ip: "router.lan")
        self.assertIn("router.lan", text)
        self.assertTrue(any(e.get("kind") == "lan_scan" for e in app.audit.tail(10)))


class MapData(PMCase):
    """Blueprint 413/434: the map's data and the System-page API (MOCK PowerShell, labelled)."""
    def test_map_data_and_page_api(self):
        app = self.make_app()
        out = json.dumps(data(("192.168.1.1", "10-20-30-40-50-60"), ("192.168.1.80", "02-11-22-AA-BB-CC")))
        fake = lambda *a, **k: types.SimpleNamespace(stdout=out, stderr="", returncode=0)   # MOCK PowerShell
        if os.name != "nt":
            from pacman_ai.winapp import winps
            self.addCleanup(setattr, winps, "argv_for", winps.argv_for)
            winps.argv_for = lambda s: ["powershell"]
        d = L.map_data(app, runner=fake, lookup=lambda ip: "")
        self.assertEqual(d["gateways"], ["192.168.1.1"])
        self.assertTrue(d["networks"][0].startswith("192.168.1."))
        by_ip = {x["ip"]: x for x in d["devices"]}
        self.assertTrue(by_ip["192.168.1.1"]["router"])
        self.assertTrue(by_ip["192.168.1.80"]["random"])
        self.assertTrue(any(x["self"] for x in d["devices"]))
        self.assertEqual(set(d["devices"][0]), {"ip", "mac", "name", "nickname", "router", "self", "random", "new", "first_seen"})
        from unittest import mock
        from pacman_ai.winapp.gui import GuiApi
        api = GuiApi.__new__(GuiApi)
        api.app = app
        with mock.patch.object(L, "map_data", return_value={"devices": [], "gateways": [], "swept": True, "networks": []}) as m:
            self.assertTrue(api.lan_map({"action": "sweep"})["swept"])
            m.assert_called_once_with(app, refresh=True)
        r = api.lan_map({"action": "nick", "ip": "192.168.1.80", "nickname": "Tablet"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(app.db.one("SELECT nickname FROM lan_devices WHERE ip=?", ("192.168.1.80",))["nickname"], "Tablet")
        self.assertFalse(api.lan_map({"action": "nick", "ip": "10.9.9.9", "nickname": "x"})["ok"])
        with self.assertRaises(ValueError):
            api.lan_map({"action": "delete"})


@unittest.skipUnless(os.name == "nt", "reads this Windows PC's real network neighbour table")
class RealWindows(PMCase):
    def test_reads_the_neighbour_table(self):
        app = self.make_app()
        out = L.scan(app, False)
        self.assertRegex(out, r"^(\d+ other device|I couldn't find your home network)")


if __name__ == "__main__":
    unittest.main()
