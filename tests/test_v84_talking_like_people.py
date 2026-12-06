import base  # noqa: F401  (puts the project on sys.path)
import types
import unittest

from pacman_ai.interface.disfluency import clean, is_unfinished
from pacman_ai.interface.voice import BargeIn


class Disfluency(unittest.TestCase):
    def test_fillers_and_stutters(self):
        self.assertEqual(clean("um open open firefox"), "open firefox")
        self.assertEqual(clean("what's the weather you know like in london"), "what's the weather like in london")
        self.assertEqual(clean("uh uh remind me to call mom"), "remind me to call mom")

    def test_self_corrections_last_version_wins(self):
        self.assertEqual(clean("open chrome no wait firefox"), "open firefox")
        self.assertEqual(clean("set a timer for five no wait ten minutes"), "set a timer for ten minutes")
        self.assertEqual(clean("volume to fifty sorry I meant thirty"), "volume to thirty")
        self.assertEqual(clean("play some music scratch that play jazz"), "play jazz")

    def test_never_invents_or_destroys(self):
        for s in ["remind me to call mom", "open firefox", "that that is fine", "turn it off"]:
            self.assertEqual(clean(s), s)
        self.assertEqual(clean("open firefox no wait"), "open firefox")
        self.assertEqual(clean("um"), "um")                 # nothing left: keep what was heard

    def test_trailing_off(self):
        self.assertTrue(is_unfinished("open the"))
        self.assertTrue(is_unfinished("remind me to um"))
        self.assertTrue(is_unfinished("play some..."))
        self.assertFalse(is_unfinished("open firefox"))
        self.assertFalse(is_unfinished(""))


class Interrupting(unittest.TestCase):
    def test_talking_over_pakman_stops_it_quickly(self):
        b = BargeIn(8, 50)
        for _ in range(12):                                  # its own voice, steady
            self.assertFalse(b.feed(800))
        fired = [b.feed(4000) for _ in range(8)]
        self.assertTrue(any(fired))
        self.assertLessEqual(fired.index(True), 5)           # within ~0.25 s of you starting

    def test_its_own_voice_does_not_interrupt_it(self):
        b = BargeIn(6, 50)
        self.assertFalse(any(b.feed(v) for v in [700, 900, 1100, 800, 1000] * 20))


class AutoBrain(unittest.TestCase):
    def make(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        from pacman_ai.winapp.gui import GuiApi
        app = t.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        calls = []
        g.ollama_action = lambda b: (calls.append(b), {"ok": True})[1]
        return app, g, calls

    def test_downloads_the_right_model_once(self):
        import os
        os.environ.pop("PACMAN_NO_AUTODOWNLOAD", None)
        app, g, calls = self.make()
        g._env = (__import__("time").time(), {"ollama_running": True, "has_recommended": False, "recommended": "llama3.1:8b", "models": []})
        self.assertIn("llama3.1:8b", g.auto_brain())
        self.assertEqual(calls, [{"action": "pull", "model": "llama3.1:8b"}])
        self.assertEqual(g.auto_brain(), "skipped")            # never twice
        self.assertEqual(len(calls), 1)

    def test_respects_choice_switch_and_ci(self):
        import os
        app, g, calls = self.make()
        g._env = (__import__("time").time(), {"ollama_running": True, "has_recommended": True, "recommended": "llama3.1:8b", "models": []})
        self.assertEqual(g.auto_brain(), "nothing to do")
        g._env = (__import__("time").time(), {"ollama_running": True, "has_recommended": False, "recommended": "llama3.1:8b", "models": []})
        os.environ["PACMAN_NO_AUTODOWNLOAD"] = "1"
        self.addCleanup(os.environ.pop, "PACMAN_NO_AUTODOWNLOAD", None)
        self.assertEqual(g.auto_brain(), "skipped")
        self.assertEqual(calls, [])


class Freedom(unittest.TestCase):
    def test_more_room_but_risky_things_still_ask(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        from pacman_ai.winapp.platform import apply_freedom
        app = t.make_app()
        done = apply_freedom(app.cfg, drives=["C:\\", "D:\\", "E:\\"])
        self.assertTrue(done)
        self.assertEqual(app.cfg.get("security.autonomy"), "autonomous")
        roots = app.cfg.get("security.fs_roots")
        self.assertTrue(any(r.startswith("D:") for r in roots) and any(r.startswith("E:") for r in roots))
        self.assertTrue(app.cfg.get("security.protected_paths"))
        self.assertEqual(apply_freedom(app.cfg, drives=["Z:\\"]), [])        # once only: later edits by the user are kept
        self.assertEqual(app.cfg.get("security.autonomy"), "autonomous")

    def test_autonomous_still_asks_for_level_three(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        app.cfg.set("security.autonomy", "autonomous")
        from types import SimpleNamespace as NS
        mk = lambda lvl: NS(name="x.y", description="d", risk=lvl)       # noqa: E731
        g = app.guardian
        self.assertEqual(g.check(mk(2), {}).verdict, "allow")
        self.assertEqual(g.check(mk(3), {}).verdict, "ask")
        self.assertEqual(g.check(mk(4), {}).verdict, "deny")


class WindowsScreenControl(unittest.TestCase):
    def test_uia_json_becomes_clickable_elements(self):
        from pacman_ai.winapp import uia
        from pacman_ai.computer import uitree
        raw = ('[{"role":"button","name":"Save","x":100,"y":200,"w":80,"h":30,"app":"Notepad","states":["showing","enabled"]},'
               '{"role":"edit","name":"","x":10,"y":50,"w":600,"h":400,"app":"Notepad","states":["showing","enabled","focused"]},'
               '{"role":"hyperlink","name":"Help","x":5000,"y":5000,"w":40,"h":20,"app":"Notepad","states":["showing"]}]')
        els = uitree.build(uia.parse(raw), (1920, 1080))
        self.assertEqual([e.name for e in els], ["Save", ""])                  # the off-screen link is dropped
        self.assertEqual(els[0].center, (140, 215))
        self.assertEqual(els[0].role, "push button")
        self.assertEqual(uitree.find(els, "save")[0].name, "Save")

    def test_one_element_and_empty_and_garbage(self):
        from pacman_ai.winapp import uia
        self.assertEqual(len(uia.parse('{"role":"button","name":"OK","x":1,"y":1,"w":9,"h":9}')), 1)
        self.assertEqual(uia.parse(""), [])
        self.assertEqual(uia.parse("not json"), [])


class HotkeyAndWarmup(unittest.TestCase):
    def test_hotkey_parsing(self):
        from pacman_ai.winapp.hotkey import parse
        self.assertEqual(parse("ctrl+alt+space"), (0x2 | 0x1, 0x20))
        self.assertEqual(parse("Win + Shift + P"), (0x8 | 0x4, ord("P")))
        self.assertEqual(parse("ctrl+f9"), (0x2, 0x6F + 9))
        for bad in ("space", "ctrl", "ctrl+nope", "", "ctrl+a+b"):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_hotkey_declines_politely_off_windows(self):
        import os
        if os.name == "nt":
            self.skipTest("this checks the non-Windows answer")
        from pacman_ai.winapp.hotkey import Hotkey
        h = Hotkey("ctrl+alt+space", lambda: None)
        self.assertFalse(h.start())
        self.assertIn("Windows", h.error)

    def test_voice_warm_up_is_silent_and_safe(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        from pacman_ai.interface.voice import Voice
        v = Voice(t.make_app().cfg, lambda *_: None)
        v.engine = lambda: "none"
        self.assertFalse(v.warm_up())                          # no piper: nothing to warm, no error

    def test_tray_icon_draws(self):
        try:
            from pacman_ai.winapp.tray import make_icon_image
            img = make_icon_image(64)
        except ImportError:
            self.skipTest("Pillow not installed here")
        self.assertEqual(img.size, (64, 64))


if __name__ == "__main__":
    unittest.main()
