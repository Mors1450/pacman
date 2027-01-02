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


try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


@unittest.skipUnless(HAVE, "playwright is not installed")
class OnTheCapabilitiesPage(PMCase):
    """Your click on the Capabilities page runs the real check; on Windows every check must pass, elsewhere it says it
    runs on Windows only. Either way the page shows the real answer, never a placeholder."""
    def test_button_runs_the_check_and_shows_the_result(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        GuiApi(app, hud, on_quit=lambda: None)
        with sync_playwright() as pw:
            try:
                b = pw.chromium.launch()
            except Exception as e:  # noqa: BLE001
                self.skipTest("Chromium is not available: %s" % str(e)[:80])
            ctx = b.new_context(viewport={"width": 1273, "height": 900})
            ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
            p = ctx.new_page()
            errs = []
            p.on("pageerror", lambda e: errs.append(str(e)))
            p.goto(f"http://127.0.0.1:{hud.port}/app")
            p.evaluate("showTab('capabilities')")
            p.click(".navset:has([data-tab=capabilities]) .navhead"); p.click("[data-tab=capabilities]")   # the rail: open the group, then the page
            p.click("#opcheck-run")
            p.wait_for_function("() => { const t = document.querySelector('#opcheck-out').textContent; "
                                "return t && t !== 'Checking…' }", timeout=90000)
            text = p.locator("#opcheck-out").text_content()
            b.close()
        self.assertEqual(errs, [])
        if os.name == "nt":
            self.assertIn("8/8 passed", text)
        else:
            self.assertIn("Windows only", text)
        self.assertTrue(any(e.get("kind") == "operator_selftest" for e in app.audit.tail(20)))
        print(f"\nOPERATOR CHECK FROM THE PAGE: {text.splitlines()[0] if text else text}")
