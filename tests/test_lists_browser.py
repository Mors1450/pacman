"""The Home page Lists card in real Chromium (Playwright): add items you type, tick one, remove one - each checked in
Pakman's database - and a list added by voice/chat shows up when Home is opened."""
import unittest

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


@unittest.skipUnless(HAVE, "playwright is not installed")
class ListsCard(PMCase):
    def test_add_tick_remove(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        app.lists.add("to-do", "call the bank")                 # as if said in chat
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
            page.evaluate("() => document.querySelector('.tab[data-tab=home]').click()")
            page.wait_for_function("() => document.querySelector('#lists').textContent.includes('call the bank')")
            page.fill("#list-name", "shopping")
            page.fill("#list-items", "milk, eggs")
            page.click("#list-add")
            page.wait_for_function("() => document.querySelector('#lists').textContent.includes('eggs')")
            self.assertEqual(page.input_value("#list-items"), "")
            page.click("input[aria-label='Tick milk on shopping']")          # the card re-renders, so wait for the new state, not .check()
            page.wait_for_selector("input[aria-label='Untick milk on shopping']")
            rows = {r["item"]: r["done"] for r in app.db.query("SELECT item, done FROM list_items WHERE list='shopping'")}
            self.assertEqual(rows, {"milk": 1, "eggs": 0})
            page.click("button[aria-label='Remove eggs from shopping']")
            page.wait_for_function("() => !document.querySelector('#lists').textContent.includes('eggs')")
            self.assertEqual([r["item"] for r in app.db.query("SELECT item FROM list_items WHERE list='shopping'")], ["milk"])
            b.close()
        self.assertEqual(errs, [])
        print("\nLISTS CARD: added, ticked and removed through the page; each checked in the database")


if __name__ == "__main__":
    unittest.main()
