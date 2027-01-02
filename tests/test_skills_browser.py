"""Skills page in a REAL browser against the REAL local server (no stubbed endpoints): review a sample skill, install exactly what was
reviewed, run its tests, disable it; add an MCP server (the test-only fixture server), approve it, list its tools and set a policy.
Skipped (and reported as skipped) where Playwright/Chromium is not installed."""
import json
import sys
import unittest
from pathlib import Path

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False

FIXTURE = str(Path(__file__).resolve().parent / "fixtures" / "mcp_test_server.py")


@unittest.skipUnless(HAVE, "playwright is not installed")
class SkillsPageInRealBrowser(PMCase):
    def until(self, cond, secs=15):
        import time
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return
            time.sleep(0.1)
        self.fail("timed out waiting for the page")

    def test_review_install_test_disable_and_mcp(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.skillhub.store import SAMPLES
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        self.addCleanup(app.mcp.close_all)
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
            p.on("dialog", lambda d: d.accept())
            p.goto(f"http://127.0.0.1:{hud.port}/app")
            p.wait_for_selector("#jv-ask")
            p.click("#jv-menu")
            p.click(".navset:has([data-tab=skills]) .navhead"); p.click("[data-tab=skills]")   # the rail: open the group, then the page
            p.wait_for_selector("#sk-samples button")
            self.assertIn("No skills installed", p.inner_text("#sk-list"))
            self.assertFalse(p.is_visible("#sk-install"))                          # nothing to install before a review
            p.fill("#sk-src", str(SAMPLES / "focus-setup"))
            p.click("#sk-review")
            p.wait_for_selector("#sk-install", state="visible")
            review = p.inner_text("#sk-review-out")
            self.assertIn("SKILL REVIEW: focus-setup", review)
            self.assertIn("system.volume", review)
            p.click("#sk-install")
            self.until(lambda: 'focus-setup 1.0.0' in p.inner_text("#sk-list"))
            self.assertIsNotNone(app.skillhub._row("focus-setup"))                 # really installed
            p.click("#sk-list button:has-text('Run tests')")
            self.until(lambda: 'tests passed' in p.inner_text("#sk-out"))
            self.assertIn("2/2 tests passed", p.inner_text("#sk-out"))
            p.click("#sk-list button:has-text('Disable')")
            p.wait_for_selector("#sk-list button:has-text('Enable')")
            self.assertEqual(app.skillhub._row("focus-setup")["enabled"], 0)

            p.fill("#mcp-name", "fixture")
            p.fill("#mcp-cmd", sys.executable)
            p.fill("#mcp-args", json.dumps(["-u", FIXTURE]))
            p.click("#mcp-add")
            self.until(lambda: 'needs approval' in p.inner_text("#mcp-list"))
            p.click("#mcp-list button:has-text('Approve starting this program')")
            p.wait_for_selector("#mcp-list button:has-text('List tools')")
            p.click("#mcp-list button:has-text('List tools')")
            self.until(lambda: 'echo' in p.inner_text("#mcp-out"))
            self.assertIn("untrusted data", p.inner_text("#mcp-out"))
            p.wait_for_selector("select[aria-label='Policy for echo']")
            p.select_option("select[aria-label='Policy for echo']", "deny")
            self.until(lambda: 'fixture/echo: deny' in p.inner_text("#mcp-out"))
            self.assertEqual(app.mcp._tool("fixture", "echo")["policy"], "deny")
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()
