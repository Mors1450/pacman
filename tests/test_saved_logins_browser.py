"""The Settings page 'Saved logins' card in real Chromium (Playwright): save a login, see it listed (site and username
only), the password box is emptied and the password never appears anywhere in the page; delete asks first."""
import unittest

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


@unittest.skipUnless(HAVE, "playwright is not installed")
class SavedLoginsPage(PMCase):
    def test_save_list_delete(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.security import logins
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        app.vault.init("correct horse battery")
        self.addCleanup(app.vault.lock)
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
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(f"http://127.0.0.1:{hud.port}/app")
            page.wait_for_selector("#jv-ask")
            page.evaluate("() => document.querySelector('.tab[data-tab=settings]').click()")
            page.wait_for_selector("#login-site", state="visible")
            page.wait_for_function("() => document.querySelector('#login-list').textContent.includes('No saved logins')")
            page.fill("#login-site", "https://www.github.com/login")
            page.fill("#login-user", "bob@example.com")
            page.fill("#login-pw", "Br0wser!probe-pass")
            page.click("#login-save")
            page.wait_for_function("() => document.querySelector('#login-list').textContent.includes('github.com - bob@example.com')")
            self.assertEqual(page.input_value("#login-pw"), "")
            self.assertNotIn("Br0wser!probe-pass", page.content())
            self.assertEqual(logins.password_for(app.vault, "github.com", "bob@example.com"), "Br0wser!probe-pass")
            # delete asks; saying no keeps it, yes removes it
            page.once("dialog", lambda d: d.dismiss())
            page.click("button[aria-label='Delete saved login for bob@example.com on github.com']")
            page.wait_for_timeout(500)
            self.assertEqual(len(logins.listing(app.vault)), 1)
            page.once("dialog", lambda d: d.accept())
            page.click("button[aria-label='Delete saved login for bob@example.com on github.com']")
            page.wait_for_function("() => document.querySelector('#login-list').textContent.includes('No saved logins')")
            self.assertEqual(logins.listing(app.vault), [])
            b.close()
        self.assertEqual(errs, [])
        print("\nSAVED LOGINS PAGE: saved, listed without the password, delete asked first, then removed")


if __name__ == "__main__":
    unittest.main()
