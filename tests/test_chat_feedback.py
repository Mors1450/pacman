"""Good / Not what I meant on Pakman's replies (blueprint item 26): recorded once, tied to the question above it, audited,
and shown on the message. Unit test on the real GuiApi + a real-browser click (skipped without Playwright)."""
import time
import types
import unittest

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False


class ChatFeedback(PMCase):
    def page(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g.add("you", "open my notes")
        g.add("pacman", "Opened Notepad.")
        return app, g, g.transcript[-1]["id"], g.transcript[-2]["id"]

    def test_not_what_i_meant_is_recorded_once_with_its_question(self):
        app, g, answer, question = self.page()
        r = g.message({"id": answer, "action": "feedback", "rating": -1})
        self.assertIn("Tell me what you meant", r["message"])
        self.assertEqual(g.transcript[-1]["rating"], -1)
        row = app.db.one("SELECT example_args FROM mistakes WHERE tool='user_feedback' ORDER BY last_seen DESC LIMIT 1")
        self.assertIn("open my notes", row["example_args"])                     # tied to the question it answered
        self.assertEqual(g.message({"id": answer, "action": "feedback", "rating": 1})["message"], "Already noted.")   # once
        self.assertTrue(any(e.get("kind") == "chat_feedback" for e in app.audit.tail(10)))
        with self.assertRaises(ValueError):
            g.message({"id": question, "action": "feedback", "rating": 1})                        # your own message: no
        g2 = g.message({"id": answer, "action": "delete"})
        self.assertTrue(g2["ok"])

    @unittest.skipUnless(HAVE, "playwright is not installed")
    def test_good_button_in_a_real_browser(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        g = GuiApi(app, hud, on_quit=lambda: None)
        g.add("you", "what time is it")
        g.add("pacman", "It's 9 pm.")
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
            p.click(".navset:has([data-tab=assistant]) .navhead"); p.click("[data-tab=assistant]")   # the rail: open the group, then the page
            p.wait_for_selector(".msg.pacman .msgbar button:has-text('Good')")
            p.click(".msg.pacman .msgbar button:has-text('Good')")
            end = time.time() + 10
            while "rated good" not in p.inner_text(".msg.pacman .msgbar") and time.time() < end:
                time.sleep(0.1)
            self.assertIn("rated good", p.inner_text(".msg.pacman .msgbar"))
            self.assertEqual(g.transcript[-1]["rating"], 1)
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()
