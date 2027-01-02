"""Blueprint 16: an answer's words show on screen as they arrive, not only whole sentences - and only the answer text:
never Pakman's JSON protocol, a tool call, <think> reasoning, or anything after Stop."""
import json
import time
import types
import unittest

from base import PMCase

from pacman_ai.core.streaming import Stream

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


def feed(stream, text, n=3):
    for i in range(0, len(text), n):
        stream.token(text[i:i + n])


class Partial(unittest.TestCase):
    def test_json_final_text_streams_word_by_word(self):
        said = []
        st = Stream(said.append, max_chars=10000, min_chars=8)
        st.begin_call("json")
        feed(st, '{"final": "Hello there, this is a long first sentence. And a sec')
        self.assertEqual(said, ["Hello there, this is a long first sentence."])
        self.assertEqual(st.partial(), "And a sec")
        self.assertNotIn("{", st.partial() + "".join(said))

    def test_tool_call_json_never_shows(self):
        st = Stream(lambda s: None)
        st.begin_call("json")
        feed(st, '{"tool": "fs.delete", "args": {"path": "C:/Users/me/secret.txt"}')
        self.assertEqual(st.partial(), "")

    def test_native_tool_call_clears_the_words(self):
        st = Stream(lambda s: None)
        st.begin_call("plain")
        feed(st, "Let me check that for y")
        self.assertEqual(st.partial(), "Let me check that for y")
        st.token("", tool_call=True)
        self.assertEqual(st.partial(), "")

    def test_think_is_hidden(self):
        st = Stream(lambda s: None)
        st.begin_call("plain")
        feed(st, "<think>the user wants the private plan</think>Sure, here it i")
        self.assertEqual(st.partial(), "Sure, here it i")
        st2 = Stream(lambda s: None)
        st2.begin_call("plain")
        feed(st2, "<think>still reasoning about the pass")
        self.assertEqual(st2.partial(), "")

    def test_stop_and_cap_hide_the_words(self):
        stopped = [False]
        st = Stream(lambda s: None, cancelled=lambda: stopped[0])
        st.begin_call("plain")
        feed(st, "Half a sente")
        stopped[0] = True
        self.assertEqual(st.partial(), "")


class GuiState(PMCase):
    def test_state_carries_live_ai_and_dashboard(self):
        """Regression: these three keys had slipped into a code comment, so the Home page and live text got nothing."""
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(state=lambda: {"approvals": [], "brain": "", "estop": False, "tasks": [],
                                                                   "system": {}, "memories": 0}), on_quit=lambda: None)
        st = g.state()
        for k in ("live", "ai", "dash"):
            self.assertIn(k, st)
        self.assertIn("running", st["ai"])
        self.assertIn("tools", st["dash"])
        self.assertGreater(st["dash"]["tools"], 100)


@unittest.skipUnless(HAVE, "playwright is not installed")
class WordsOnScreen(PMCase):
    def test_half_written_sentence_appears_on_the_main_screen(self):
        import threading
        from pacman_ai.core.brain import Backend
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        gate = threading.Event()

        class Slow(Backend):
            kind, name, streams = "local", "ollama", True

            def available(self):
                return True

            def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, tools=None,
                         stream=None):
                full = json.dumps({"final": "Your build finished cleanly with no warnings at all."})
                if stream is not None:
                    stream.begin_call("json")
                    cut = full.index("no warnings")
                    feed(stream, full[:cut], 4)
                    gate.wait(8)
                    feed(stream, full[cut:], 4)
                return full

        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        app.cfg.set("voice.speak_replies", False)
        app.router.backends = {"ollama": Slow(), "offline": app.router.backends["offline"]}
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        self.addCleanup(gate.set)
        g = GuiApi(app, hud, on_quit=lambda: None)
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
            g.send({"text": "how did the build go", "speak": False})
            t0 = time.time()
            page.wait_for_function("() => (document.querySelector('#jv-reply')||{}).textContent.includes('Your build finished cleanly with')",
                                   timeout=8000)
            seen = page.locator("#jv-reply").text_content()
            shown_after = time.time() - t0
            self.assertNotIn("no warnings", seen)                     # the model hasn't written that part yet
            self.assertNotIn("{", seen)
            gate.set()
            page.wait_for_function("() => document.querySelector('#jv-reply').textContent.includes('no warnings at all')",
                                   timeout=8000)
            b.close()
            self.assertEqual(errs, [])
        print(f"\nSTREAMED WORDS: '{seen.strip()}' on screen {shown_after:.2f} s after sending, before the sentence ended")
