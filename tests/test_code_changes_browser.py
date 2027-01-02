"""Projects > Code changes in a REAL browser against the REAL local server: a code job Pakman did is listed with its files, and
"Undo this job" restores the original file and removes the one it created - checked on disk, not just on the page.
The model is a labelled scripted stand-in (tests/base.Scripted); everything else is the real app. Skipped without Playwright."""
import unittest
from pathlib import Path

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False

JOB = {"files": {"calc.py": "def add(a, b):\n    return a + b\n",
                 "tests/test_calc.py": "import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add\n"
                                       "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"},
       "notes": "scripted"}


@unittest.skipUnless(HAVE, "playwright is not installed")
class CodeChangesPage(PMCase):
    def until(self, cond, secs=15):
        import time
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return
            time.sleep(0.1)
        self.fail("timed out waiting for the page")

    def test_list_and_undo_a_code_job(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        app.cfg.set("security.autonomy", "autonomous")            # risk-2 undo runs on the click; nothing higher is involved
        proj = Path(self.home) / "site"
        proj.mkdir()
        (proj / "calc.py").write_text("# my original\n", encoding="utf-8")
        self.script(app, [JOB])
        app.code_agent.run("write add", str(proj))
        self.assertIn("return a + b", (proj / "calc.py").read_text(encoding="utf-8"))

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
            p.wait_for_selector("#jv-ask")
            p.click("#jv-menu")
            p.click(".navset:has([data-tab=projects]) .navhead"); p.click("[data-tab=projects]")   # the rail: open the group, then the page
            p.wait_for_selector("#codechanges button")
            text = p.inner_text("#codechanges").lower()
            self.assertIn("write add", text)
            self.assertIn("2 file(s), 1 new", text)
            self.assertIn("tests passed", text)
            p.click("#codechanges button")
            self.until(lambda: "undone" in p.inner_text("#codechanges"))
            self.assertEqual((proj / "calc.py").read_text(encoding="utf-8"), "# my original\n")   # on disk, not just on screen
            self.assertFalse((proj / "tests" / "test_calc.py").exists())
            self.assertEqual(p.locator("#codechanges button").count(), 0)                    # no second undo offered
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()
