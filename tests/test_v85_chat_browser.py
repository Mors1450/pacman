"""ACCEPTANCE: chat in a REAL browser against the REAL local server (no stubbed endpoints).
Type -> Enter -> answer from a real tool -> follow-up -> reload -> restart the server -> history is back.
Skipped (and reported as skipped) where Playwright/Chromium is not installed."""
import os
import types
import unittest

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False


@unittest.skipUnless(HAVE, "playwright is not installed")
class ChatInRealBrowser(PMCase):
    def until(self, cond, secs=15, state=None):
        import time
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return
            time.sleep(0.1)
        extra = ""
        if state:                                       # what the page showed - the Files step flaked on CI without a clue
            try:
                extra = ": " + state()
            except Exception as e:  # noqa: BLE001
                extra = f": (couldn't read the page: {e})"
        self.fail("timed out waiting for the page" + extra)

    def serve(self, app):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        hud = HudServer(app, port=0)
        hud.start()
        g = GuiApi(app, hud, on_quit=lambda: None)
        return hud, g

    def test_send_receive_follow_up_reload_restart(self):
        app = self.make_app()
        app.voice = None
        app.cfg.set("voice.speak_replies", False)
        app.cfg.set("hud.allow_actions", True)             # the desktop launcher turns this on too
        hud, g = self.serve(app)
        try:
            with sync_playwright() as pw:
                try:
                    b = pw.chromium.launch()
                except Exception as e:  # noqa: BLE001
                    self.skipTest("Chromium is not available: %s" % str(e)[:80])
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.wait_for_selector("#jv-ask")
                self.assertTrue(p.is_visible("#jv-tri") and p.is_visible(".jvname"))                  # the black screen with the triangle and the name
                self.assertEqual(p.inner_text(".jvname"), "PAKMAN")
                p.fill("#jv-ask", "what is 20 percent of 90")                                         # talk to it from that screen
                p.press("#jv-ask", "Enter")
                self.until(lambda: "18" in p.inner_text("#jv-reply"))                                 # only the answer is shown
                self.assertEqual(p.input_value("#jv-ask"), "")
                p.click("#jv-menu")                                                                    # the menu button brings the sidebar back
                self.assertTrue(p.is_visible(".dash"))                                                 # Home is the dashboard
                p.click(".navset:has([data-tab=assistant]) .navhead"); p.click("[data-tab=assistant]")   # the rail: open the group, then the page
                p.wait_for_selector("#ask")
                p.fill("#ask", "what is 15 percent of 240")
                p.press("#ask", "Enter")
                p.wait_for_selector(".msg.you:has-text('15 percent of 240')", timeout=8000)          # shown immediately
                p.wait_for_selector(".msg.pacman:has-text('36')", timeout=15000)                      # a real tool computed it
                self.assertEqual(p.input_value("#ask"), "")
                p.fill("#ask", "what is 10 percent of 50")
                p.press("#ask", "Enter")
                self.until(lambda: p.locator(".msg.pacman").count() >= 3)
                n = p.locator(".msg.you").count()
                self.assertEqual(n, 3)                                                               # no duplicate submissions
                p.reload()
                p.wait_for_selector("#jv-menu")
                p.click("#jv-menu")
                p.click(".navset:has([data-tab=assistant]) .navhead"); p.click("[data-tab=assistant]")   # the rail: open the group, then the page
                p.wait_for_selector(".msg.you:has-text('15 percent of 240')", timeout=8000)          # survives a page reload
                p.fill("#ask", "line one")
                p.press("#ask", "Shift+Enter")
                p.keyboard.type("line two")
                self.assertEqual(p.input_value("#ask"), "line one\nline two")                        # Shift+Enter = new line, no send
                self.assertEqual(p.locator(".msg.you").count(), 3)
                p.fill("#ask", "")
                # a failed send must give the text back
                p.route("**/api/app/send", lambda r: r.abort())
                p.fill("#ask", "do not lose me")
                p.press("#ask", "Enter")
                self.until(lambda: p.input_value("#ask") == "do not lose me")
                import os
                d = os.path.join(self.home, "shown")
                os.makedirs(d)
                open(os.path.join(d, "visible-file.txt"), "w").write("x")
                p.click(".navset:has([data-tab=files]) .navhead"); p.click("[data-tab=files]")   # the rail: open the group, then the page                                                           # the Files page runs a real tool
                p.fill("#f-path", d)
                p.click("#f-list")
                self.until(lambda: "visible-file.txt" in p.inner_text("#fb-list"), 25,                # the folder browser lists it
                           state=lambda: f"fb-path={p.inner_text('#fb-path')!r} f-out={p.inner_text('#f-out')[:200]!r} "
                                         f"f-path={p.input_value('#f-path')!r} list={p.inner_text('#fb-list')[:200]!r}")
                p.click(".navset:has([data-tab=assistant]) .navhead"); p.click("[data-tab=assistant]")   # the rail: open the group, then the page
                p.unroute("**/api/app/send")
                p.fill("#ask", "")
                # conversations: New -> separate history -> switch back -> delete needs a second click
                p.click("#newconv")
                self.until(lambda: p.locator(".msg.you").count() == 0)
                self.assertEqual(p.locator(".conv").count(), 2)
                p.fill("#ask", "what is 2 percent of 50")
                p.press("#ask", "Enter")
                p.wait_for_selector(".msg.pacman", timeout=15000)
                self.assertEqual(p.locator(".msg.you").count(), 1)
                p.locator(".conv .convt").nth(1).click()                                              # the older conversation
                self.until(lambda: p.locator(".msg.you:has-text('15 percent of 240')").count() == 1)
                p.locator(".conv .convx").nth(0).click()                                              # first click only arms the delete
                self.assertEqual(p.locator(".conv").count(), 2)
                p.locator(".conv .convx").nth(0).click()
                self.until(lambda: p.locator(".conv").count() == 1)
                self.assertEqual(errs, [])
                b.close()
            hud.stop()
            hud, g = self.serve(app)                                                                 # "restart the application"
            self.assertEqual(len(g.convs), 1)                                                        # conversations survive the restart too
            self.assertGreaterEqual(len([m for m in g.transcript if m["who"] == "you"]), 1)
        finally:
            hud.stop()


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAVE, "playwright is not installed")
class RepliesRenderInRealBrowser(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):      # (inherited test runs once, in the parent class)
        pass

    def test_markdown_code_and_model_picker(self):
        app = self.make_app()
        app.voice = None
        app.cfg.set("voice.speak_replies", False)
        app.cfg.set("hud.allow_actions", True)
        self.script(app, [{"final": "## Plan\n**Bold** and `x = 1`\n- one\n- two\n<img src=x onerror=alert(1)>\n```python\nprint('hi')\n```"}])
        hud, g = self.serve(app)
        try:
            with sync_playwright() as pw:
                try:
                    b = pw.chromium.launch()
                except Exception as e:  # noqa: BLE001
                    self.skipTest("Chromium is not available: %s" % str(e)[:80])
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.wait_for_selector("#jv-menu")
                p.click("#jv-menu")
                p.click(".navset:has([data-tab=assistant]) .navhead"); p.click("[data-tab=assistant]")   # the rail: open the group, then the page
                p.fill("#ask", "write me a tiny plan")
                p.press("#ask", "Enter")
                p.wait_for_selector(".msg.pacman strong:has-text('Bold')", timeout=15000)
                last = p.locator(".msg.pacman").last
                self.assertEqual(last.locator(".mdh").inner_text(), "Plan")
                self.assertEqual(last.locator("ul.mdlist li").count(), 2)
                self.assertEqual(last.locator(".icode").inner_text(), "x = 1")
                self.assertEqual(last.locator("pre.codeblk").inner_text(), "print('hi')")
                self.assertEqual(last.locator(".codelang").inner_text(), "python")
                self.assertEqual(last.locator("img").count(), 0)                    # markup in a reply is shown as text, never run
                self.assertIn("<img src=x", last.inner_text())
                self.assertTrue(p.is_visible("#chatmodel"))                         # model picker in the chat
                p.screenshot(path=__import__("os").path.join(self.home, "md.png"))
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class SystemAndSecurityPages(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_system_and_security_pages_show_real_data(self):
        import os
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        app.security.raise_alert("high", "process", "WindowsUpdater.exe is using 584% CPU", "t:1")
        hud, g = self.serve(app)
        shots = os.environ.get("PAKMAN_SHOTS", self.home)
        try:
            with sync_playwright() as pw:
                try:
                    b = pw.chromium.launch()
                except Exception as e:  # noqa: BLE001
                    self.skipTest("Chromium is not available: %s" % str(e)[:80])
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.wait_for_selector("#jv-menu")
                p.click("#jv-menu")
                p.click(".navset:has([data-tab=health]) .navhead"); p.click("[data-tab=health]")   # the rail: open the group, then the page
                p.wait_for_selector("#sy-procs table tr:nth-child(2)", timeout=15000)
                self.assertRegex(p.inner_text("#sy-mem"), r"\d+%")
                self.assertRegex(p.inner_text("#sy-disk"), r"\d+%")
                self.assertIn("Running", p.inner_text("#sy-ai"))
                p.screenshot(path=os.path.join(shots, "system.png"))
                p.click(".navset:has([data-tab=security]) .navhead"); p.click("[data-tab=security]")   # the rail: open the group, then the page
                p.wait_for_selector("#sec-critical .secrow:has-text('584%')", timeout=10000)
                self.assertTrue(p.is_visible("#sec-quick select"))
                p.screenshot(path=os.path.join(shots, "security.png"))
                p.click("#sec-critical .secrow:has-text('584%') button")              # Dismiss
                p.wait_for_selector("#sec-critical:has-text('Nothing')", timeout=10000)
                p.select_option("#sec-quick label:first-child select", "deny")
                self.until(lambda: app.permissions.policy("fs.read") == "deny")
                p.click("[data-tab=settings]")
                p.fill("#s-brain\\.temperature", "0.6")
                p.press("#s-brain\\.temperature", "Tab")
                self.until(lambda: app.cfg.get("brain.temperature") == 0.6)
                p.screenshot(path=os.path.join(shots, "settings.png"))
                p.click("[data-goto=voice]")
                self.assertTrue(p.is_visible("#tab-voice"))
                p.click(".navset:has([data-tab=agents]) .navhead"); p.click("[data-tab=agents]")   # the rail: open the group, then the page
                p.wait_for_selector("#sc-list:has-text('Nothing scheduled')", timeout=10000)
                p.fill("#sc-what", "check my disk space")
                p.fill("#sc-when", "every day at 9:00")
                p.click("#sc-add")
                p.wait_for_selector("#approvals .appr", timeout=10000)                  # scheduling autonomous work asks first
                p.click("#approvals .appr button.primary")
                p.wait_for_selector("#sc-list:has-text('check my disk space')", timeout=10000)
                p.screenshot(path=os.path.join(shots, "agents.png"))
                p.click(".navset:has([data-tab=memory]) .navhead"); p.click("[data-tab=memory]")   # the rail: open the group, then the page
                p.fill("#mem-new", "I like short answers")
                p.select_option("#mem-kind", "preference")
                p.press("#mem-new", "Enter")
                p.wait_for_selector("#mem-list .memrow:has-text('I like short answers')", timeout=10000)
                self.assertIn("from: you, on the Memory page", p.inner_text("#mem-list"))      # where each memory came from (276)
                p.click("#mem-filters .chip:has-text('Preferences')")
                p.click("#mem-list .memrow button:has-text('Edit')")
                p.fill("#mem-list .memrow input", "I like very short answers")
                p.press("#mem-list .memrow input", "Enter")
                p.wait_for_selector("#mem-list .memrow:has-text('very short')", timeout=10000)
                self.assertIn("from: your correction (was: you, on the Memory page)", p.inner_text("#mem-list"))
                p.click("#mem-list .memrow button:has-text('Forget')")
                p.click("#mem-list .memrow button:has-text('Really forget?')")
                self.until(lambda: "very short" not in p.inner_text("#mem-list"), 10)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class PictureInChat(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_generated_picture_is_shown_on_the_pakman_screen(self):
        from test_v86_images import T as _Img
        app = self.make_app()
        app.voice = None
        app.cfg.set("voice.speak_replies", False)
        app.cfg.set("hud.allow_actions", True)
        app.cfg.set("brain.fast_path", True)
        _Img._maker(self, app)                                   # fake picture service (labelled mock)
        hud, g = self.serve(app)
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.fill("#jv-ask", "draw me a picture of a cat astronaut")
                p.press("#jv-ask", "Enter")
                p.wait_for_selector("#jv-reply img.genimg", timeout=15000)
                self.until(lambda: p.evaluate("document.querySelector('#jv-reply img.genimg').naturalWidth") > 0)   # really loaded (CSP allows it)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class FilesPageInRealBrowser(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_browse_rename_copy_delete(self):
        import os
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        work = os.path.join(self.home, "work")
        os.makedirs(os.path.join(work, "photos"))
        open(os.path.join(work, "notes.txt"), "w").write("hello")
        app.cfg.set("security.fs_roots", [self.home])
        hud, g = self.serve(app)
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.click("#jv-menu")
                p.click(".navset:has([data-tab=files]) .navhead"); p.click("[data-tab=files]")   # the rail: open the group, then the page
                # the page loads your home folder when the tab opens; let that finish first, or its answer can land in the
                # box between Playwright clearing it and typing (CI run 52693136999: 'C:\\Users\\runneradminC:\\...\\work')
                p.wait_for_function("() => document.querySelector('#fb-path').textContent.trim().length > 0", timeout=15000)
                p.fill("#f-path", work)
                p.press("#f-path", "Enter")
                try:
                    p.wait_for_selector(".fbrow:has-text('notes.txt')", timeout=15000)
                except Exception:  # noqa: BLE001 - say what the page showed instead
                    raise AssertionError(f"folder not listed: path box {p.input_value('#f-path')!r}, showing "
                                         f"{p.inner_text('#fb-path')!r}, message {p.inner_text('#f-out')!r}") from None
                self.assertIn("photos", p.inner_text(".fbrow >> nth=0"))                # folders first
                self.assertFalse(p.is_disabled("#fb-up"))                                 # Up works (it was dead since 17 Dec)
                was = p.inner_text("#fb-path")
                p.click("#fb-up")
                p.wait_for_function("w => document.querySelector('#fb-path').textContent !== w", arg=was)
                p.wait_for_selector(".fbrow:has-text('work')")
                p.click(".fbrow button.fbname:has-text('work')")
                p.wait_for_selector(".fbrow:has-text('notes.txt')")
                row = ".fbrow:has-text('notes.txt')"
                p.click(row + " button:has-text('Copy')")
                self.until(lambda: os.path.exists(os.path.join(work, "notes (copy).txt")))
                p.wait_for_selector(".fbrow:has-text('notes (copy).txt')")                 # the list has refreshed
                p.click(".fbrow:has(.fbname:text-is('notes.txt')) button:has-text('Rename')")
                p.fill(".fbrow input", "renamed.txt")
                p.press(".fbrow input", "Enter")
                p.wait_for_selector("#approvals .appr", timeout=10000)                   # moving/renaming asks first
                p.click("#approvals .appr button.primary")
                self.until(lambda: os.path.exists(os.path.join(work, "renamed.txt")))
                self.until(lambda: p.locator("#approvals .appr").count() == 0)          # the rename prompt is gone before the next
                p.wait_for_selector(".fbrow:has-text('renamed.txt')", timeout=10000)
                r2 = ".fbrow:has-text('renamed.txt')"
                p.click(r2 + " button:has-text('Delete')")
                p.click(r2 + " button:has-text('Really delete?')")
                p.wait_for_selector("#approvals .appr:has-text('delete')", timeout=10000)   # the DELETE prompt, not a stale one
                p.click("#approvals .appr:has-text('delete') button.primary")
                try:
                    self.until(lambda: not os.path.exists(os.path.join(work, "renamed.txt")), secs=30)
                except AssertionError:                                      # say WHY (the tool's own answer), not just "timed out"
                    self.fail("the delete didn't happen; the page said: " + p.inner_text("#f-out")[:400])
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class PlainPakmanScreen(ChatInRealBrowser):
    """The user: 'i dont wanna see its code and what its doing on the screen i just want it to do it'."""
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_screen_hides_paths_tool_names_links_and_json(self):
        app = self.make_app()
        app.voice = None
        app.cfg.set("voice.speak_replies", False)
        hud, g = self.serve(app)
        raw = ("I used browser.pullup and opened it: https://www.bestbuy.ca/en-ca/category/e-bikes/123\n"
               "{\"tool\": \"fs.list\", \"args\": {}}\nSaved as C:\\Users\\me\\AppData\\Pakman\\notes.txt\n\nSources:\n- https://en.wikipedia.org/wiki/X")
        g.add("you", "pull up e-bikes")
        g.add("pacman", raw)
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                self.until(lambda: "bestbuy.ca" in p.inner_text("#jv-reply"))
                shown = p.inner_text("#jv-reply")
                self.assertEqual(shown.strip(), "Opened it: bestbuy.ca")
                for bad in ("browser.pullup", "https://", "C:\\", "\"tool\"", "Sources", "wikipedia"):
                    self.assertNotIn(bad, shown)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class HearCheckCard(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_yes_no_card_walks_through_speakers(self):
        import os
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)             # the desktop launcher turns this on too
        hud, g = self.serve(app)
        said = []
        g.hear.say = said.append                                  # no sound hardware here (labelled fake)
        g.hear.outputs_fn = lambda: [{"name": "Speakers (Pebble V3)", "virtual": False}]
        g.hear.piper_fn = lambda: True
        g.hear.answer("start")
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.wait_for_selector("#jv-hear:not([hidden])", timeout=15000)
                self.assertIn("1 of 3", p.inner_text("#jv-hear-msg"))
                shot = os.environ.get("PM_SHOT")
                if shot:
                    p.screenshot(path=shot)
                p.click("#jv-hear-no")
                self.until(lambda: "2 of 3" in p.inner_text("#jv-hear-msg"))
                p.click("#jv-hear-no")
                self.until(lambda: "Pebble V3" in p.inner_text("#jv-hear-msg"))
                p.click("#jv-hear-yes")
                self.until(lambda: "keep using" in p.inner_text("#jv-hear-msg"))
                self.assertTrue(app.cfg.get("voice.hear_confirmed"))
                self.assertEqual(app.cfg.get("audio.output_device"), "Speakers (Pebble V3)")
                p.click("#jv-hear-x")
                self.until(lambda: p.is_hidden("#jv-hear"))
                self.assertEqual(len(said), 4)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class AudioCheckPage(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_nine_steps_show_with_their_evidence(self):
        import os
        from test_v87_audio_check import FakeHooks
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        hud, g = self.serve(app)
        g.acheck.hooks = FakeHooks(speech=("piper", 0, "Failed to load voice"))      # labelled fake hardware
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                ctx = b.new_context(viewport={"width": 1273, "height": 900})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.evaluate("showTab('voice')")
                p.click("#t-acheck")
                self.until(lambda: p.locator("#ac-steps li.acstep.pass").count() == 8, 20)
                self.assertEqual(p.locator("#ac-steps li.acstep.fail").count(), 1)
                self.assertIn("Failed to load voice", p.inner_text("#ac-steps"))
                shot = os.environ.get("PM_SHOT")
                if shot:
                    p.locator("#ac-steps").scroll_into_view_if_needed()
                    p.screenshot(path=shot)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class SmarterBrainCard(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_offer_get_and_not_now(self):
        import time as _t
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        hud, g = self.serve(app)
        env = {"ollama_running": True, "ollama_installed": True, "models": ["llama3.2:3b"], "gpus": [], "ram_gb": 32, "recommended": "qwen3.5:9b", "has_recommended": False}
        g._env = (_t.time() + 3600, env)                        # fake Ollama facts (labelled mock): no network here
        pulled = []
        g._pull = lambda model: (pulled.append(model), g.pull.update(done=True, pct=100, status="ready"))
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                ctx = b.new_context(viewport={"width": 1273, "height": 819})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.wait_for_selector("#jv-brain:not([hidden])", timeout=15000)
                self.assertIn("qwen3.5:9b", p.inner_text("#jv-brain-msg"))
                p.click("#jv-brain-go")
                self.until(lambda: pulled == ["qwen3.5:9b"])
                p.click("#jv-brain-no")
                self.until(lambda: p.is_hidden("#jv-brain"))
                self.assertEqual(app.cfg.get("brain.upgrade_dismissed"), "qwen3.5:9b")
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


@unittest.skipUnless(HAVE, "playwright is not installed")
class AIProvidersPage(ChatInRealBrowser):
    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_providers_card_keys_routes_budget_and_test(self):
        import os
        from unittest import mock
        from pacman_ai.core import brain as B
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        app.vault.init("correct horse battery")                      # a real (temporary) encrypted vault
        hud, g = self.serve(app)
        sent = []

        def fake_post(url, payload, headers, timeout):                # labelled mock of the provider's HTTP API
            sent.append((url, payload, headers.get("Authorization")))
            return {"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 1}}
        try:
            with sync_playwright() as pw, mock.patch.object(B, "_post", fake_post):
                b = pw.chromium.launch()
                ctx = b.new_context(viewport={"width": 1273, "height": 1100})
                ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.evaluate("showTab('ai')")
                p.wait_for_selector("#aip-rows tr", timeout=15000)
                body = p.inner_text("#aip-rows")
                for name in ("DeepSeek", "xAI Grok", "Mistral", "OpenRouter", "LM Studio", "Ollama"):
                    self.assertIn(name, body)
                row = p.locator("#aip-rows tr", has_text="DeepSeek")
                row.locator("input[type=password]").fill("sk-test-deepseek-123")
                row.locator("button", has_text="Save").click()
                self.until(lambda: app.vault.get("deepseek_api_key") == "sk-test-deepseek-123")
                self.until(lambda: "Ready" in p.locator("#aip-rows tr", has_text="DeepSeek").inner_text())
                p.locator("#aip-rows tr", has_text="DeepSeek").locator("button", has_text="Test").click()
                self.until(lambda: "Works: deepseek-v4-flash" in p.locator("#aip-rows tr", has_text="DeepSeek").inner_text())
                self.assertEqual(sent[-1][2], "Bearer sk-test-deepseek-123")
                p.locator("#aip-routes label", has_text="Coding").locator("input").fill("deepseek:deepseek-v4-pro")
                p.locator("#aip-routes label", has_text="Coding").locator("input").press("Tab")
                self.until(lambda: app.cfg.get("brain.routes", {}).get("code") == "deepseek:deepseek-v4-pro")
                p.locator("#aip-agent-routes input[data-agent=research_agent]").fill("deepseek")          # one agent, its own AI
                p.locator("#aip-agent-routes input[data-agent=research_agent]").press("Tab")
                self.until(lambda: app.cfg.get("brain.agent_routes", {}).get("research_agent") == "deepseek")
                p.fill("#aip-budget", "2.5")
                p.locator("#aip-budget").press("Tab")
                self.until(lambda: app.cfg.get("brain.cloud_budget_usd_day") == 2.5)
                self.until(lambda: "deepseek / deepseek-v4-flash: 1 call" in p.inner_text("#aip-usage"))
                self.assertNotIn("sk-test-deepseek-123", p.content())         # the key is never shown back
                shot = os.environ.get("PM_SHOT")
                if shot:
                    p.locator("#aip-card").screenshot(path=shot)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class MissionQuestionOnAgentsPage(ChatInRealBrowser):
    """A mission that needs your answer shows one real button per option; clicking one runs the step with that choice.
    Real server, runtime and page; the app.open tool is a labelled FAKE that only knows two app names."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_clicking_an_option_answers_and_the_mission_finishes(self):
        import os
        import tempfile
        from pacman_ai.core.actions import needs_choice
        from pacman_ai.ext.registry import Tool
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        opened = []

        def open_app(name, args=""):                                   # FAKE app.open
            if name not in ("spotify", "spotify widget"):
                raise needs_choice(FileNotFoundError, f"couldn't find an app called '{name}'. Did you mean one of these?", "name",
                                   ["spotify", "spotify widget"])
            opened.append(name)
            return f"launched {name}"
        app.registry.register(Tool("app.open", "FAKE open", {"name": "app", "args?": "a"}, open_app, 1, "test"))
        app.orchestrator.verifier.checks.pop("app.open", None)     # the FAKE launches nothing: the real tasklist check would fail it
        rt = app.opmissions
        mid = rt.create("open spotfy", [{"tool": "app.open", "args": {"name": "spotfy"}, "specialist": "windows_operator"}],
                        specialist="windows_operator", interactive=False, start=True)
        self.assertEqual(rt.wait(mid, 20), "blocked")
        hud, g = self.serve(app)
        try:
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
                p.evaluate("showTab('agents')")
                p.click(".navset:has([data-tab=agents]) .navhead"); p.click("[data-tab=agents]")   # the rail: open the group, then the page
                btn = p.locator("#op-list button", has_text="Use spotify widget")
                btn.wait_for(timeout=15000)
                self.assertIn("needs_answer", p.inner_text("#op-list"))
                p.locator("#op-list").screenshot(path=os.path.join(tempfile.gettempdir(), "pakman_mission_question.png"))
                btn.click()
                self.until(lambda: rt._m(mid)["status"] == "completed")
                self.assertEqual(opened, ["spotify widget"])
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class PrivacyButtonInRealBrowser(ChatInRealBrowser):
    """The Privacy button really switches privacy mode, shows its state, and capture is then refused. Real server, page, registry."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_privacy_button_switches_and_blocks_capture(self):
        import os
        import tempfile
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)                      # as the desktop app sets it
        hud, g = self.serve(app)
        try:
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
                p.click("#jv-menu")                                      # the menu shows the nav with Emergency Stop + Privacy
                btn = p.locator("#privacy")
                btn.wait_for(timeout=15000)
                self.assertEqual(btn.inner_text(), "Privacy: off")
                btn.click()
                self.until(lambda: app.cfg.get("privacy.mode") is True)
                self.until(lambda: p.locator("#privacy").inner_text() == "Privacy: ON")
                p.locator("#privacy").screenshot(path=os.path.join(tempfile.gettempdir(), "pakman_privacy_button.png"))
                self.assertFalse(app.registry.call("screen.capture", {}).ok)
                r = p.request.get(f"http://127.0.0.1:{hud.port}/api/app/screen.png")
                self.assertEqual(r.status, 403)
                p.locator("#privacy").click()
                self.until(lambda: app.cfg.get("privacy.mode") is False)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class BacklogOnProjectsPage(ChatInRealBrowser):
    """The Projects page shows the coding backlog; Approve goes through the real approval prompt and the item becomes approved;
    Drop drops it. Real server, page, registry and Guardian; no model involved."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_approve_through_the_prompt_and_drop(self):
        import os
        import tempfile
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        proj = os.path.join(self.home, "Documents", "PakmanProjects", "site")
        os.makedirs(proj)
        a = app.backlog.add(proj, "dark mode toggle", "the toggle remembers the choice")
        d = app.backlog.add(proj, "old idea")
        hud, g = self.serve(app)
        try:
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
                p.evaluate("showTab('projects')")
                p.click(".navset:has([data-tab=projects]) .navhead"); p.click("[data-tab=projects]")   # the rail: open the group, then the page                                  # the tab click loads the page's data
                card = p.locator(f"#backlog [data-item='{a}']")
                card.wait_for(timeout=15000)
                self.assertIn("Done when: the toggle remembers the choice", card.inner_text())
                self.assertIn("proposed", card.inner_text())
                card.locator("button", has_text="Approve").click()
                p.wait_for_selector("#approvals .appr", timeout=10000)          # approving a backlog item asks first
                p.click("#approvals .appr button.primary")
                self.until(lambda: app.backlog.get(a)["status"] == "approved")
                self.until(lambda: "approved" in p.locator(f"#backlog [data-item='{a}']").inner_text())
                p.locator("#backlog").screenshot(path=os.path.join(tempfile.gettempdir(), "pakman_backlog.png"))
                p.locator(f"#backlog [data-item='{d}'] button", has_text="Drop").click()
                self.until(lambda: app.backlog.get(d)["status"] == "dropped")
                self.until(lambda: p.locator(f"#backlog [data-item='{d}']").count() == 0)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class AppPermissionsOnSecurityPage(ChatInRealBrowser):
    """The Security page's 'Apps Pakman may control' card really blocks an app and, after the approval prompt, allows it again.
    Real server, page, registry and Guardian."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_block_then_allow_through_the_prompt(self):
        import os
        import tempfile
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        hud, g = self.serve(app)
        try:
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
                p.evaluate("showTab('security')")
                self.until(lambda: "any app, except" in p.inner_text("#apps-policy"))
                p.fill("#apps-name", "discord")
                p.click("#apps-block")
                self.until(lambda: "discord.exe" in app.cfg.get("control.blocked_apps", []))
                self.until(lambda: "Blocked by you: discord.exe" in p.inner_text("#apps-policy"))
                p.locator("#apps-card").screenshot(path=os.path.join(tempfile.gettempdir(), "pakman_app_permissions.png"))
                p.fill("#apps-name", "discord")
                p.click("#apps-allow")
                p.wait_for_selector("#approvals .appr", timeout=10000)          # loosening asks first
                p.click("#approvals .appr button.primary")
                self.until(lambda: "discord.exe" not in app.cfg.get("control.blocked_apps", []))
                self.until(lambda: "Blocked by you: none" in p.inner_text("#apps-policy"))
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class ActionTraceOnAgentsPage(ChatInRealBrowser):
    """Opening a mission's 'Action trace' on the Agents page shows the real journal: what ran, and its verification."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_trace_opens_with_the_real_steps(self):
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        rt = app.opmissions
        mid = rt.create("check the PC", [{"tool": "system.info", "args": {}, "specialist": "intelligence_analyst"}],
                        specialist="intelligence_analyst", interactive=False, start=True)
        self.assertEqual(rt.wait(mid, 20), "completed")
        hud, g = self.serve(app)
        try:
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
                p.evaluate("showTab('agents')")
                p.click(".navset:has([data-tab=agents]) .navhead"); p.click("[data-tab=agents]")   # the rail: open the group, then the page
                tr = p.locator(f"details.optrace[data-mission='{mid}']")
                tr.wait_for(timeout=15000)
                tr.locator("summary").click()
                self.until(lambda: "started system.info" in tr.inner_text())
                self.assertIn("done - verification", tr.inner_text())
                self.until(lambda: "/80 AI calls" in p.inner_text("#tab-agents"))        # the mission's shared model budget (172)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class VoiceTranscriptsOnVoicePage(ChatInRealBrowser):
    """Blueprint 63: the Voice page lists what Pakman heard by voice; one line or all of them can be deleted, and typed
    messages are never touched. Real server, page and transcript store."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_review_delete_one_and_clear(self):
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        hud, g = self.serve(app)
        g.add("you", g.VOICE_MARK + "open spotify")
        g.add("you", "a typed message")
        g.add("you", g.VOICE_MARK + "what's the weather")
        try:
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
                p.evaluate("showTab('voice')")
                self.until(lambda: "open spotify" in p.inner_text("#vt-list"))
                self.assertNotIn("a typed message", p.inner_text("#vt-list"))
                p.locator("#vt-list .perm", has_text="open spotify").locator("button").click()
                self.until(lambda: "open spotify" not in p.inner_text("#vt-list"))
                texts = [m["text"] for c in g.convs.values() for m in c["messages"]]
                self.assertNotIn(g.VOICE_MARK + "open spotify", texts)
                self.assertIn("a typed message", texts)
                p.click("#vt-clear")
                p.click("#vt-clear")                                          # second click confirms
                self.until(lambda: "Nothing heard by voice yet" in p.inner_text("#vt-list"))
                texts = [m["text"] for c in g.convs.values() for m in c["messages"]]
                self.assertEqual([t for t in texts if t.startswith(g.VOICE_MARK)], [])
                self.assertIn("a typed message", texts)
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class TerminalPanelOnProjectsPage(ChatInRealBrowser):
    """Blueprint 596: the Projects page terminal previews Guardian's verdict before running, runs a harmless command for real,
    and a risky one waits for the approval prompt. Real server, page, Guardian and shell."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_preview_run_and_ask(self):
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        hud, g = self.serve(app)
        try:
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
                p.evaluate("showTab('projects')")
                p.fill("#term-cmd", "Remove-Item -Recurse -Force C:\\\\Users")
                p.click("#term-preview")
                self.until(lambda: "Risk" in p.inner_text("#term-risk"))
                self.assertRegex(p.inner_text("#term-risk"), r"Risk [234]")          # never "runs straight away" (Windows rates it higher)
                self.assertEqual(p.inner_text("#term-out"), "")                    # a preview runs nothing
                p.fill("#term-cmd", "echo pakman-terminal-ok")
                p.click("#term-preview")
                self.until(lambda: p.inner_text("#term-risk").startswith("Risk 0"))
                from pacman_ai.core import offline
                self.assertEqual(offline.intent("run in powershell in C:\\code: git status"),          # what "Run in chat" sends
                                 {"tool": "terminal.run", "args": {"command": "git status", "cwd": "C:\\code"}})
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class NetworkMapOnSystemPage(ChatInRealBrowser):
    """Blueprint 413/434: the System page draws your own network (internet -> router -> devices) from the real neighbour
    table, device names stay text (no HTML runs), and a nickname saved from the map is stored. Real server and page."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_map_real_then_recorded(self):
        from unittest import mock
        from pacman_ai.winapp import lan
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)                           # what the real app sets at start
        hud, g = self.serve(app)
        try:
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
                p.on("dialog", lambda d: (errs.append("dialog: " + d.message), d.dismiss()))
                p.goto(f"http://127.0.0.1:{hud.port}/app")
                p.evaluate("showTab('health')")
                if os.name == "nt":                             # the real neighbour table of this Windows machine
                    p.click("#nm-load")
                    self.until(lambda: "Select a device" in p.inner_text("#nm-status") or "Couldn't" in p.inner_text("#nm-status"), 90)
                    print("\nREAL NETWORK MAP: " + p.inner_text("#nm-status"))
                    self.assertNotIn("Couldn't", p.inner_text("#nm-status"))
                    self.assertGreaterEqual(p.locator("#nm-map .nm-node").count(), 1)
                rows = [{"ip": "192.168.1.1", "mac": "aa:bb:cc:00:00:01", "router": True, "random": False, "self": False,
                         "name": "router.lan", "nickname": "", "new": False, "first_seen": 1.7e9},
                        {"ip": "192.168.1.20", "mac": "aa:bb:cc:00:00:20", "router": False, "random": False, "self": True,
                         "name": "", "nickname": "", "new": False, "first_seen": 1.7e9},
                        {"ip": "192.168.1.33", "mac": "da:bb:cc:00:00:33", "router": False, "random": True, "self": False,
                         "name": "<img src=x onerror=alert(1)>", "nickname": "", "new": True, "first_seen": 1.7e9}]
                app.db.script("CREATE TABLE IF NOT EXISTS lan_devices(mac TEXT PRIMARY KEY, ip TEXT, name TEXT, nickname TEXT, "
                              "first_seen REAL, last_seen REAL)")
                app.db.run("INSERT OR REPLACE INTO lan_devices(mac,ip,name,nickname,first_seen,last_seen) VALUES(?,?,?,?,?,?)",
                           ("da:bb:cc:00:00:33", "192.168.1.33", "<img src=x onerror=alert(1)>", "", 1.7e9, 1.7e9))
                nets = [{"ip": "192.168.1.20", "prefix": 24, "gateway": "192.168.1.1", "alias": "Wi-Fi"}]
                with mock.patch.object(lan, "read", return_value=(rows, nets, False)):
                    p.click("#nm-load")
                    self.until(lambda: "3 devices on 192.168.1.20/24 on Wi-Fi" in p.inner_text("#nm-status"))
                    self.assertIn("1 new since last time", p.inner_text("#nm-status"))
                    self.assertEqual(p.locator("#nm-map .nm-node").count(), 4)            # internet + router + 2 devices
                    self.assertEqual(p.locator("#nm-map .nm-node.router").count(), 1)
                    self.assertEqual(p.locator("#nm-map .nm-node.self").count(), 1)
                    self.assertEqual(p.locator("#nm-map .nm-node.new").count(), 1)
                    self.assertEqual(p.locator("#nm-map img").count(), 0)                 # the device's 'name' stayed text
                    node = p.locator("#nm-map .nm-node.new")
                    node.focus()
                    p.keyboard.press("Enter")                                             # keyboard works, not only the mouse
                    self.until(lambda: "192.168.1.33" in p.inner_text("#nm-detail"))
                    self.assertIn("usually a phone or tablet", p.inner_text("#nm-detail"))
                    p.fill("#nm-detail input", "Sam's phone")
                    p.click("#nm-detail button")
                    self.until(lambda: app.db.one("SELECT nickname FROM lan_devices WHERE mac=?", ("da:bb:cc:00:00:33",))["nickname"] == "Sam's phone")
                    self.until(lambda: "Sam's phone" in p.inner_text("#nm-map"))
                self.assertEqual(errs, [])
                b.close()
        finally:
            hud.stop()


class CompanionQRPairing(ChatInRealBrowser):
    """Blueprint 472: the phone page opened from the pairing QR link fills in the code, removes it from the address bar,
    shows the expected certificate fingerprint, pairs, and shows the same check code the PC lists for that phone.
    Real companion HTTPS server, real phone page in Chromium, real WebCrypto."""

    def test_send_receive_follow_up_reload_restart(self):
        pass

    def test_qr_link_pairs_and_check_codes_match(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("the companion's certificate needs the cryptography package")
        app = self.make_app()
        app.voice = None
        app.cfg.set("remote.enabled", True)
        app.cfg.set("remote.bind", "127.0.0.1")
        app.cfg.set("remote.port", 0)
        rc = app.remote
        self.assertTrue(rc.start()["running"])
        try:
            pairing = rc.new_pair_code()
            with sync_playwright() as pw:
                try:
                    b = pw.chromium.launch()
                except Exception as e:  # noqa: BLE001
                    self.skipTest("Chromium is not available: %s" % str(e)[:80])
                ctx = b.new_context(ignore_https_errors=True, viewport={"width": 400, "height": 800})   # self-signed, like a phone's first visit
                p = ctx.new_page()
                errs = []
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.goto(pairing["link"])
                self.until(lambda: p.input_value("#p-code") == pairing["code"])
                self.assertNotIn("#", p.url)                                          # the code left the address bar
                self.assertIn(rc.fp[:23], p.inner_text("#p-fp"))                       # 'AB:CD:...' prefix shown to compare
                p.fill("#p-name", "Test phone")
                p.click("#p-go")
                self.until(lambda: "Check code:" in p.inner_text("#p-out"), 20)
                shown = p.inner_text("#p-out").split("Check code: ")[1][:7]
                listed = [d for d in rc.devices() if d["name"] == "Test phone"]
                self.assertEqual(len(listed), 1)
                self.assertEqual(shown, listed[0]["check"])
                self.assertEqual(errs, [])
                b.close()
        finally:
            rc.stop()
