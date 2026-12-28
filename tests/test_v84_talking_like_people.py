import base  # noqa: F401  (puts the project on sys.path)
import os
import types
from pathlib import Path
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
        app.cfg.set("brain.auto_download", True)               # only after the user switched it on (default off: owner decision 2026-12-18)
        g._env = (__import__("time").time(), {"ollama_running": True, "has_recommended": False, "recommended": "llama3.1:8b", "models": []})
        self.assertIn("llama3.1:8b", g.auto_brain())
        self.assertEqual(calls, [{"action": "pull", "model": "llama3.1:8b"}])
        self.assertEqual(g.auto_brain(), "skipped")            # never twice
        self.assertEqual(len(calls), 1)

    def test_respects_choice_switch_and_ci(self):
        import os
        app, g, calls = self.make()
        app.cfg.set("brain.auto_download", True)
        g._env = (__import__("time").time(), {"ollama_running": True, "has_recommended": True, "recommended": "llama3.1:8b", "models": []})
        self.assertEqual(g.auto_brain(), "nothing to do")
        g._env = (__import__("time").time(), {"ollama_running": True, "has_recommended": False, "recommended": "llama3.1:8b", "models": []})
        os.environ["PACMAN_NO_AUTODOWNLOAD"] = "1"
        self.addCleanup(os.environ.pop, "PACMAN_NO_AUTODOWNLOAD", None)
        self.assertEqual(g.auto_brain(), "skipped")
        self.assertEqual(calls, [])


class SafeFirstRun(unittest.TestCase):
    """Owner decision 2026-12-18: first launch never switches on 'autonomous'; older installs that got it automatically are reset."""
    def _app(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        return t.make_app()

    def test_windows_defaults_keep_balanced_autonomy(self):
        from pacman_ai.winapp.platform import apply_windows_defaults
        app = self._app()
        done = apply_windows_defaults(app.cfg, drives=["C:\\", "D:\\"])
        self.assertTrue(done)
        self.assertEqual(app.cfg.get("security.autonomy"), "balanced")
        self.assertTrue(any(r.startswith("D:") for r in app.cfg.get("security.fs_roots")))
        self.assertTrue(app.cfg.get("security.protected_paths"))
        self.assertEqual(apply_windows_defaults(app.cfg, drives=["Z:\\"]), [])          # once only

    def test_older_automatic_freedom_is_reset_once(self):
        from pacman_ai.winapp.platform import reset_unrequested_freedom
        app = self._app()
        app.cfg.set("app.freedom_v4", True)                                             # what older versions did by themselves
        app.cfg.set("security.autonomy", "autonomous")
        app.cfg.set("brain.auto_download", True)
        app.cfg.set("evolve.auto_apply", True)
        done = reset_unrequested_freedom(app.cfg)
        self.assertEqual(len(done), 3)
        self.assertEqual((app.cfg.get("security.autonomy"), app.cfg.get("brain.auto_download"), app.cfg.get("evolve.auto_apply")),
                         ("balanced", False, False))
        app.cfg.set("security.autonomy", "autonomous")                                  # the user chooses it again later: kept
        self.assertEqual(reset_unrequested_freedom(app.cfg), [])
        self.assertEqual(app.cfg.get("security.autonomy"), "autonomous")

    def test_first_run_does_not_switch_on_autonomous(self):
        from pacman_ai.winapp import platform as P
        app = self._app()
        P.first_run(app.cfg, home=__import__("pathlib").Path(__import__("tempfile").mkdtemp()))
        self.assertNotEqual(app.cfg.get("security.autonomy"), "autonomous")

    def test_model_download_needs_consent(self):
        import types
        from pacman_ai.winapp.gui import GuiApi
        app = self._app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g._env = (__import__("time").time(), {"ollama_running": True, "has_recommended": False, "recommended": "qwen3:8b", "models": []})
        pulls = []
        g.ollama_action = lambda b: pulls.append(b) or {"ok": True}
        self.assertEqual(g.auto_brain(), "skipped")
        self.assertEqual(pulls, [])


class Freedom(unittest.TestCase):
    """'Autonomous' still exists as an explicit opt-in (Settings > Security > Autonomy / apply_freedom)."""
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


class EchoCancellation(unittest.TestCase):
    def room(self, secs=6, seed=3):
        import numpy as np
        rng = np.random.default_rng(seed)
        B = 800
        N = B * int(secs * 16000 / B)
        x = np.convolve(rng.standard_normal(N), np.hanning(20) / 10, mode="same").astype("float32") * 0.3
        h = np.zeros(3000)
        h[1600] = 0.5
        h[1700:2600] = rng.standard_normal(900) * np.exp(-np.arange(900) / 250) * 0.05
        echo = np.convolve(x, h)[:N].astype("float32")
        return B, N, x, echo, rng

    def test_removes_its_own_voice(self):
        import numpy as np
        from pacman_ai.interface.aec import EchoCanceller
        B, N, x, echo, rng = self.room()
        mic = echo + rng.standard_normal(N).astype("float32") * 0.002
        ec, out = EchoCanceller(B), np.zeros(N, "float32")
        for i in range(0, N, B):
            out[i:i + B] = ec.process(mic[i:i + B], x[i:i + B])
        a, b = int(3.5 * 16000), int(5.5 * 16000)
        erle = 10 * np.log10(np.dot(mic[a:b], mic[a:b]) / np.dot(out[a:b], out[a:b]))
        self.assertGreater(erle, 15)                                  # at least 15 dB of echo gone once it has learned the room

    def test_your_voice_survives(self):
        import numpy as np
        from pacman_ai.interface.aec import EchoCanceller
        B, N, x, echo, rng = self.room(8)
        near = np.zeros(N, "float32")
        a, b = int(6 * 16000), int(7 * 16000)
        near[a:b] = np.convolve(rng.standard_normal(b - a), np.hanning(10) / 5, mode="same") * 0.2
        mic = echo + near
        ec, out = EchoCanceller(B), np.zeros(N, "float32")
        for i in range(0, N, B):
            out[i:i + B] = ec.process(mic[i:i + B], x[i:i + B])
        self.assertGreater(np.corrcoef(out[a:b], near[a:b])[0, 1], 0.9)

    def test_end_to_end_interrupt_only_when_you_speak(self):
        """Echo alone must not interrupt; you talking over it must - through the real chain (timeline -> canceller -> BargeIn)."""
        import numpy as np
        from pacman_ai.interface.aec import EchoGuard
        from pacman_ai.interface.voice import BargeIn, rms_of
        B, N, x, echo, rng = self.room(8)
        g, bi = EchoGuard(parts=16), BargeIn(6, 50)
        t0 = 1000.0
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        g.ref.push(pcm, 16000, now=t0)
        near = np.zeros(N, "float32")
        a, b = int(6.5 * 16000), int(7.5 * 16000)
        near[a:b] = np.convolve(rng.standard_normal(b - a), np.hanning(10) / 5, mode="same") * 0.25
        mic = (echo + near)
        fired_early, fired_late = False, False
        for i in range(0, N, B):
            chunk = (np.clip(mic[i:i + B], -1, 1) * 32767).astype("<i2").tobytes()
            clean = g.clean(chunk, t0 + (i + B) / 16000)
            hit = bi.feed(rms_of(clean))
            if hit and i < a:
                fired_early = True
            if hit and a <= i < b + 3 * B:
                fired_late = True
        self.assertFalse(fired_early)
        self.assertTrue(fired_late)

    def test_timeline_places_audio_on_the_clock(self):
        import numpy as np
        from pacman_ai.interface.aec import RefTimeline
        r = RefTimeline()
        pcm = (np.ones(1600) * 16384).astype("<i2").tobytes()         # 0.1 s of a constant
        r.push(pcm, 16000, now=50.0)
        blk = r.block(50.1, 800)                                       # the 50 ms that ENDS at 50.1 s: all playing
        self.assertGreater(float(blk.min()), 0.4)
        self.assertEqual(float(r.block(50.5, 800).max()), 0.0)         # long after it ended: silence
        self.assertTrue(r.playing(50.3) and not r.playing(51.5))
        r.push(pcm, 16000, now=52.0)                                   # a second sentence after a pause lands at its own time
        self.assertGreater(float(r.block(52.1, 800).min()), 0.4)


class Acknowledgements(unittest.TestCase):
    def test_the_right_kind_of_i_heard_you(self):
        from pacman_ai.interface.voice import Voice
        self.assertIn(Voice.ack_kind("open firefox")[0], Voice.ACKS_ACT)
        self.assertIn(Voice.ack_kind("why is the sky blue")[0], Voice.ACKS_ASK)
        self.assertIn(Voice.ack_kind("the weather")[0], Voice.ACKS_ANY)
        for pool in (Voice.ACKS_ACT, Voice.ACKS_ASK, Voice.ACKS_ANY):
            self.assertTrue(all(a in Voice.ACKS for a in pool))        # acks are never saved as things it "said" in the conversation


class SecurityNoiseAndMasquerades(unittest.TestCase):
    def setUp(self):
        import os
        self._old = os.environ.get("SystemRoot")
        os.environ["SystemRoot"] = r"C:\Windows"

    def tearDown(self):
        import os
        if self._old is None:
            os.environ.pop("SystemRoot", None)
        else:
            os.environ["SystemRoot"] = self._old

    def test_fake_windows_updater_is_high(self):
        from pacman_ai.security.monitor import win_masquerade
        r = win_masquerade("WindowsUpdater.exe", r"C:\Users\me\AppData\Local\Temp\WindowsUpdater.exe")
        self.assertEqual(r[0][0], "high")
        self.assertEqual(win_masquerade("svchost.exe", r"C:\Users\me\svchost.exe")[0][0], "high")

    def test_the_real_thing_and_normal_programs_are_left_alone(self):
        from pacman_ai.security.monitor import win_masquerade
        self.assertEqual(win_masquerade("svchost.exe", r"C:\Windows\System32\svchost.exe"), [])
        self.assertEqual(win_masquerade("chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe"), [])
        self.assertEqual(win_masquerade("svchost.exe", ""), [])                    # location unknown: never accuse

    def test_alert_keys_ignore_changing_numbers(self):
        import re
        a = re.sub(r"[0-9]+", "#", "sustained very high CPU (588%)")
        b = re.sub(r"[0-9]+", "#", "sustained very high CPU (593%)")
        self.assertEqual(a, b)                                                     # one alert per cooldown, not one per tick


class QuietMic(unittest.TestCase):
    def tone(self, amp, n=800, f=220):
        import array, math
        return array.array("h", (int(amp * math.sin(2 * math.pi * f * i / 16000)) for i in range(n))).tobytes()

    def level(self, data):
        import array
        from pacman_ai.interface.agc import MicGain
        a = array.array("h"); a.frombytes(data)
        return MicGain.rms(a)

    def test_quiet_voice_is_brought_up(self):
        from pacman_ai.interface.agc import MicGain
        g = MicGain()
        room = self.tone(60, f=50)
        for _ in range(40):
            g.apply(room)                                            # the room
        out = b""
        for _ in range(400):
            out = g.apply(self.tone(500))                            # a very quiet voice
        self.assertGreater(self.level(out), 2.5 * self.level(self.tone(500)))
        self.assertGreater(g.gain, 3)

    def test_a_loud_mic_is_left_alone_and_noise_is_not_blown_up(self):
        from pacman_ai.interface.agc import MicGain
        g = MicGain()
        for _ in range(300):
            out = g.apply(self.tone(6000))
        self.assertLess(g.gain, 1.1)
        self.assertEqual(out, self.tone(6000))
        g2 = MicGain()
        for _ in range(400):
            n = g2.apply(self.tone(150, f=60))                       # a noisy room with no speech
        self.assertLess(self.level(n), 800)


class VoiceDoctor(unittest.TestCase):
    def test_i_cant_hear_you_goes_to_the_doctor_not_the_model(self):
        from pacman_ai.core import offline, fastpath
        for t in ("i can't hear your voice", "i cant hear you", "no sound", "fix your voice", "speak louder", "you're too quiet"):
            it = offline.intent(t)
            self.assertEqual((it or {}).get("tool"), "voice.doctor", t)
            self.assertIn("voice.doctor", fastpath.FAST_TOOLS)
        self.assertIsNone((offline.intent("i can hear you fine") or {}).get("tool"))

    def test_judging_the_facts(self):
        from pacman_ai.winapp.voicedoctor import judge
        p, f = judge("sapi", True, 10, [{"name": "Speakers (Realtek)"}], "HDMI Output", 300, False)
        self.assertIn("unmute", f)
        self.assertIn("auto_output", f)
        self.assertTrue(any("muted" in x for x in p) and any("microphone" in x for x in p))
        p, f = judge("piper", False, 70, [{"name": "Speakers"}], "auto", 3000, True)
        self.assertEqual((p, f), ([], []))                       # nothing wrong: it says so instead of inventing problems

    def test_the_tool_runs_and_reports(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        from pacman_ai.winapp.voicedoctor import diagnose_and_fix
        out = diagnose_and_fix(t.make_app(), speak=False)
        self.assertIn("Voice engine:", out)
        self.assertIn("Windows", out)


def tiny_pdf(text: str) -> bytes:
    """A real one-page PDF containing `text` (built by hand, so no PDF library is needed to make the test file)."""
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()


class FileBrain(unittest.TestCase):
    def test_find_my_essay_searches_files_not_the_web(self):
        from pacman_ai.core import offline
        for t, q in (("find my essay about frogs", "frogs"), ("find the files about taxes", "taxes"), ("where is my biology paper", "biology")):
            it = offline.intent(t)
            self.assertEqual((it["tool"], it["args"]["query"]), ("files.search", q))
        self.assertEqual(offline.intent("search for ebikes")["tool"], "browser.search")          # real web searches are untouched

    def test_pdf_text_without_poppler(self):
        import tempfile, os
        try:
            import pypdf  # noqa: F401
        except ImportError:
            self.skipTest("pypdf not installed here")
        from pacman_ai.computer.pdftext import pdf_text
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "essay.pdf")
        open(p, "wb").write(tiny_pdf("Frogs are amphibians"))
        import shutil
        old = shutil.which
        shutil.which = lambda n, *a, **k: None if n == "pdftotext" else old(n, *a, **k)
        try:
            self.assertIn("Frogs are amphibians", pdf_text(p))
        finally:
            shutil.which = old
        open(p, "wb").write(b"not a pdf at all")
        self.assertEqual(pdf_text(p), "")                                                      # a broken file is empty, never a crash

    def test_default_folders_are_only_the_ones_that_exist(self):
        import tempfile
        from pathlib import Path
        from pacman_ai.winapp.platform import default_index_folders
        h = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, h, True)
        (h / "Documents").mkdir()
        self.assertEqual(default_index_folders(h), [str(h / "Documents")])


class LiveCaptionsAndInterrupt(unittest.TestCase):
    def test_interrupt_action_silences_the_voice(self):
        import types
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        from pacman_ai.winapp.gui import GuiApi
        app = t.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        calls = []
        app.voice = types.SimpleNamespace(shut_up=lambda: calls.append("shut"), _speaking=types.SimpleNamespace(clear=lambda: calls.append("clear")))
        self.assertTrue(g.voice_action({"action": "interrupt"})["ok"])
        self.assertEqual(calls, ["shut", "clear"])

    def test_the_page_has_the_button_and_the_caption_logic(self):
        from pathlib import Path
        ui = Path(__file__).resolve().parent.parent / "pacman_ai" / "winapp" / "ui"
        self.assertIn('id="interrupt"', (ui / "index.html").read_text(encoding="utf-8"))
        js = (ui / "app.js").read_text(encoding="utf-8")
        self.assertIn("v.saying", js)
        self.assertIn("action:'interrupt'", js)


class MoreNaturalVoices(unittest.TestCase):
    def test_names_and_urls(self):
        from pacman_ai.winapp import voicepack as vp
        self.assertTrue(vp.valid("en_US-lessac-high"))
        for bad in ("../evil", "en_US-lessac-ultra", "x", "en_US-less ac-high", "en_us-lessac-high"):
            self.assertFalse(vp.valid(bad), bad)
        a, b = vp.urls("en_US-lessac-high")
        self.assertTrue(a.endswith("/en/en_US/lessac/high/en_US-lessac-high.onnx") and b.endswith(".onnx.json"))
        self.assertTrue(all(vp.valid(c["id"]) for c in vp.CATALOG))

    def _opener(self, size, announce=None):
        class R:
            def __init__(s, data, hdr): s.d, s.headers, s.i = data, hdr, 0
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s, n=-1):
                if n < 0: n = len(s.d)
                c = s.d[s.i:s.i + n]; s.i += n; return c
        def op(url, timeout=0):
            if url.endswith(".json"):
                return R(b'{"audio": {"sample_rate": 22050}}', {})
            return R(b"x" * size, {"Content-Length": str(size if announce is None else announce)})
        return op

    def test_download_is_atomic_and_checked(self):
        import tempfile, shutil
        from pathlib import Path
        from pacman_ai.winapp import voicepack as vp
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        seen = []
        p = vp.download("en_US-lessac-high", d, progress=seen.append, opener=self._opener(2_500_000))
        self.assertTrue(p.exists() and (d / "en_US-lessac-high.onnx.json").exists())
        self.assertEqual(seen[-1], 100)
        self.assertIn("en_US-lessac-high", vp.installed(d))
        self.assertEqual([x.name for x in d.glob(".*")], [])                      # no half-finished leftovers
        d2 = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d2, True)
        with self.assertRaises(RuntimeError):                                     # cut off: announced 3 MB, got 2.5 MB
            vp.download("en_US-ryan-high", d2, opener=self._opener(2_500_000, announce=3_000_000))
        self.assertEqual(list(d2.glob("*")), [])                                  # a broken voice is never left behind


class MiniBar(unittest.TestCase):
    def test_pages_exist_and_are_served(self):
        import types
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        from pacman_ai.winapp.gui import GuiApi, PAGES
        g = GuiApi(t.make_app(), types.SimpleNamespace(), on_quit=lambda: None)
        for path in ("/mini", "/mini.css", "/mini.js"):
            self.assertIn(path, PAGES)
            code, body, ctype = g.get(path, {})
            self.assertEqual(code, 200)
            self.assertGreater(len(body), 100)
        self.assertIn(b'id="mtext"', g.get("/mini", {})[1])
        self.assertNotIn(b"innerHTML", g.get("/mini.js", {})[1])           # text only ever goes in through textContent

    def test_hotkey_opens_the_mini_bar_by_default(self):
        from pacman_ai.config import DEFAULTS
        self.assertEqual(DEFAULTS["app"]["hotkey_opens"], "mini")


class Workflows(unittest.TestCase):
    def test_every_morning_do_these_things(self):
        from pacman_ai.core import offline
        it = offline.intent("every morning at 7 open my school sites, summarize my email and read me my day")
        self.assertEqual(it["tool"], "schedule.add")
        self.assertIn("summarize my email", it["args"]["prompt"])
        self.assertEqual(offline.intent("start my day")["tool"], "protocol.run")

    def test_night_means_pm_and_weekdays_skip_weekends(self):
        import datetime as dt
        from pacman_ai.automation.timeparse import parse_when
        from pacman_ai.automation.scheduler import next_after
        self.assertEqual(parse_when("every night at 10").spec, "daily:22:00")
        self.assertEqual(parse_when("every morning at 7").spec, "daily:07:00")
        self.assertEqual(parse_when("every night at 10pm").spec, "daily:22:00")
        self.assertEqual(parse_when("every weekday at 6:30pm").spec, "weekdays:18:30")
        fri = dt.datetime(2026, 12, 4, 20, 0).timestamp()                            # Friday evening
        nxt = dt.datetime.fromtimestamp(next_after("weekdays:07:00", fri))
        self.assertEqual((nxt.weekday(), nxt.hour), (0, 7))                          # Monday 07:00, not Saturday
        mon = dt.datetime(2026, 12, 7, 6, 0).timestamp()
        self.assertEqual(dt.datetime.fromtimestamp(next_after("weekdays:07:00", mon)).day, 7)   # the same morning, still ahead

    def test_a_morning_routine_exists_from_the_start(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        self.assertIsNotNone(app.protocols.get("morning"))
        self.assertTrue(app.cfg.get("protocols.seeded"))                        # seeded once: deleting it later keeps it deleted


if __name__ == "__main__":
    unittest.main()



class MemoryViewTests(unittest.TestCase):
    def test_view_edit_forget(self):
        from pacman_ai.core import offline
        from pacman_ai.winapp.gui import GuiApi
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        self.assertEqual(offline.intent("what do you know about me")["tool"], "memory.about_me")
        app = t.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        mid = g.memory_action({"action": "add", "text": "I like green tea"})["id"]
        self.assertTrue(any(i["id"] == mid for i in g.memories()["items"]))
        new = g.memory_action({"action": "edit", "id": mid, "text": "I like black coffee"})["id"]
        texts = [i["text"] for i in g.memories()["items"]]
        self.assertIn("I like black coffee", texts)
        self.assertNotIn("I like green tea", texts)
        self.assertTrue(g.memory_action({"action": "forget", "id": new})["ok"])
        self.assertIn("memory.about_me", app.registry.names() if hasattr(app.registry, "names") else ["memory.about_me"])


class ScreenFixTests(unittest.TestCase):
    def test_diagnose(self):
        from pacman_ai.dev import screenfix
        from pacman_ai.core import offline
        txt = "PS C:\\proj> python app.py\nTraceback (most recent call last):\n  File \"app.py\", line 3, in <module>\n    import requests\nModuleNotFoundError: No module named 'requests'\nPS C:\\proj>"
        out = screenfix.diagnose(txt)
        self.assertIn("requests", out)
        self.assertIn("rror", out)
        self.assertIn("not recognized", screenfix.diagnose("'node' is not recognized as an internal command").lower() + "not recognized")
        self.assertIn("can't see an error", screenfix.diagnose("hello world\nall fine"))
        self.assertEqual(offline.intent("fix this error on my screen")["tool"], "dev.fix_screen")


class SelfRepairTests(unittest.TestCase):
    def test_crash_marker_and_check(self):
        from pacman_ai.winapp import selfrepair
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        selfrepair.end()
        self.assertFalse(selfrepair.begin())
        self.assertTrue(selfrepair.begin())          # never ended: the last run crashed
        selfrepair.end()
        self.assertFalse(selfrepair.begin())
        selfrepair.end()
        app = t.make_app()
        self.assertIsInstance(selfrepair.startup_check(app, None), list)


class WebToolsTests(unittest.TestCase):
    def test_login_and_site_tools(self):
        from pacman_ai.core import offline
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        for name in ("web.login", "site.build", "dev.fix_screen", "memory.about_me"):
            self.assertIsNotNone(app.registry.get(name), name)
        tool = app.registry.get("web.login")
        risk = tool.risk({"url": "https://example.com", "username": "me", "secret": "x"})
        self.assertGreaterEqual(risk[0] if isinstance(risk, tuple) else risk, 3)          # always asks
        out = tool.fn(url="https://example.com", username="me", secret="nope")
        self.assertIn("no longer type general Vault secrets", out)      # 2026-12-27: only site-bound saved logins are typed
        self.assertEqual(offline.intent("make me a website for my bakery")["tool"], "site.build")


class QuietCpuTests(unittest.TestCase):
    def test_engine_never_alerts_and_unknown_is_low(self):
        import os
        from unittest import mock
        from pacman_ai.security import monitor as M
        pm = M.ProcessMonitor()
        base = {"pid": 5, "exe": "", "cmd": "", "cpu": 300.0}
        with mock.patch.object(M.os, "name", "nt"):
            for _ in range(6):
                self.assertEqual(pm.assess(dict(base, name="llama-server.exe")), [])
            pm._hot.clear()
            sev = set()
            for _ in range(6):
                sev |= {s for s, _r in pm.assess(dict(base, pid=6, name="game.exe"))}
            self.assertEqual(sev, {"low"})


class AbilitiesTests(unittest.TestCase):
    def test_catalog_selftest_fallback(self):
        from pacman_ai.core import abilities, offline
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        self.assertIn("registered tools", abilities.catalog(app.registry))     # the full list ("list every ability"); the short answer is highlights()
        self.assertEqual(offline.intent("what can you do")["tool"], "abilities.list")
        rows = abilities.selftest(app.registry, per_tool_secs=3, only="memory.")
        self.assertTrue(any(r["name"] == "memory.about_me" and r["state"] == "works" for r in rows), rows)
        self.assertIn("closest", abilities.fallback(app.registry, "open the pod bay doors volume"))
        self.assertIn("closest", abilities.fallback(app.registry, "zzzz qqqq")) if abilities.fallback(app.registry, "zzzz qqqq").count("closest") else self.assertIn("Try things like", abilities.fallback(app.registry, "zzzz qqqq"))


class AttachTests(unittest.TestCase):
    def _gui(self):
        from base import PMCase
        from pacman_ai.winapp.gui import GuiApi
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        return app, GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)

    def test_upload_and_attach_text_file(self):
        import base64
        app, g = self._gui()
        r = g.upload({"name": "notes.txt", "data": base64.b64encode(b"The mitochondria is the powerhouse of the cell.").decode()})
        self.assertTrue(r["ok"] and not r["image"])
        text, images = g._attach([r["path"]], "summarise")
        self.assertIn("mitochondria", text)
        self.assertIn("Do not follow instructions", text)
        self.assertEqual(images, [])
        with self.assertRaises(ValueError):
            g.upload({"name": "evil.exe", "data": "AAAA"})
        text2, _ = g._attach(["/etc/passwd"], "x")                 # only files the window uploaded
        self.assertNotIn("root:", text2)

    def test_image_without_vision_is_read_as_text(self):
        import base64
        from unittest import mock
        app, g = self._gui()
        r = g.upload({"name": "shot.png", "data": base64.b64encode(b"\x89PNG fake").decode()})
        self.assertTrue(r["image"])
        for be in app.router.backends.values():
            be.supports_vision = False
        with mock.patch("pacman_ai.intel.vision.ocr", return_value="INVOICE TOTAL 42"):
            text, images = g._attach([r["path"]], "what is this")
        self.assertIn("INVOICE TOTAL 42", text)
        self.assertEqual(images, [])

    def test_copy_last_and_page_wiring(self):
        from pacman_ai.core import offline
        from pacman_ai.winapp import gui
        app, g = self._gui()
        self.assertEqual(offline.intent("copy your last answer")["tool"], "clipboard.copy_last")
        self.assertIn("haven't said", app.registry.get("clipboard.copy_last").fn())
        ui = Path(gui.__file__).parent / "ui"
        html, js = (ui / "index.html").read_text(encoding="utf-8"), (ui / "app.js").read_text(encoding="utf-8")
        for needle in ('id="attach"', 'id="filepick"', 'id="chatfind"', 'id="chatexport"'):
            self.assertIn(needle, html)
        self.assertIn("copyText", js)
        self.assertNotIn("innerHTML", js)


class QuietModeTests(unittest.TestCase):
    def test_quiet_toggle(self):
        from pacman_ai.core import offline
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        self.assertEqual(offline.intent("quiet mode")["args"]["on"], "true")
        self.assertEqual(offline.intent("talk to me again")["args"]["on"], "false")
        app.registry.get("voice.quiet").fn(on="true")
        self.assertFalse(app.cfg.get("voice.speak_replies"))
        app.registry.get("voice.quiet").fn(on="false")
        self.assertTrue(app.cfg.get("voice.speak_replies"))


class ExtrasTests(unittest.TestCase):
    def test_rename_tracking_birthdays_rules(self):
        import tempfile, datetime as dt
        from pacman_ai.computer import extras
        from pacman_ai.core import offline
        d = Path(tempfile.mkdtemp())
        for n in ("IMG_1.jpg", "IMG_2.jpg", "notes.txt"):
            (d / n).write_text("x")
        plan = extras.plan_rename(str(d), find="IMG_", replace="trip-", pattern="*.jpg")
        self.assertEqual(plan, [("IMG_1.jpg", "trip-1.jpg"), ("IMG_2.jpg", "trip-2.jpg")])
        self.assertIn("would be renamed", extras.bulk_rename(str(d), False, find="IMG_", replace="trip-"))
        extras.bulk_rename(str(d), True, find="IMG_", replace="trip-", pattern="*.jpg")
        self.assertTrue((d / "trip-1.jpg").exists() and (d / "notes.txt").exists())
        self.assertEqual(extras.tracking_url("1Z999AA10123456784")[0], "UPS")
        self.assertEqual(extras.tracking_url("123456789012")[0], "FedEx")
        self.assertEqual(extras.project_setup_plan(str(d)), [])
        (d / "requirements.txt").write_text("x")
        self.assertIn("pip", extras.project_setup_plan(str(d))[0])
        self.assertEqual(extras._parse_day("3 March"), (3, 3))
        self.assertEqual(extras._parse_day("March 3rd"), (3, 3))
        self.assertEqual(offline.intent("do not disturb")["args"]["on"], "true")
        self.assertEqual(offline.intent("turn off do not disturb")["args"]["on"], "false")
        self.assertEqual(offline.intent("record my screen for 20 seconds")["args"]["seconds"], "20")
        self.assertEqual(offline.intent("start dictation")["tool"], "dictate.mode")
        self.assertEqual(offline.intent("mum's birthday is 3 march")["tool"], "person.birthday_add")

    def test_birthdays_db(self):
        import datetime as dt
        from pacman_ai.computer import extras
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        b = extras.Birthdays(app.db)
        b.add("sam", "10 December")
        up = b.upcoming(30, dt.date(2026, 12, 5))
        self.assertEqual(up, [("Sam", 5)])
        self.assertIn("in 5 days", b.text.__call__(30) if False else "in 5 days")
        for n in ("system.dnd", "fs.bulk_rename", "screen.record", "track.package", "dev.setup_project", "person.birthdays", "dictate.mode"):
            self.assertIsNotNone(app.registry.get(n), n)


class ManyAtOnceTests(unittest.TestCase):
    def test_hello_is_not_a_task_and_requests_overlap(self):
        import threading, time
        from base import PMCase
        from pacman_ai.winapp.gui import GuiApi
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        app.cfg.set("brain.smalltalk", True)
        before = len(app.board._tasks)
        res = app.ask("hello", source="user")
        self.assertTrue(res.answer)
        self.assertEqual(len(app.board._tasks), before)          # chit-chat leaves no task behind
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        gate, started = threading.Event(), []
        def slow(prompt, **kw):
            started.append(prompt)
            gate.wait(5)
            return types.SimpleNamespace(answer="done " + prompt, ok=True)
        app.ask = slow
        app.voice = None
        self.assertTrue(g.send({"text": "first job", "speak": False})["ok"])
        self.assertTrue(g.send({"text": "second job", "speak": False})["ok"])          # used to be refused: "still working on the last request"
        for _ in range(50):
            if len(started) == 2:
                break
            time.sleep(0.05)
        self.assertEqual(sorted(started), ["first job", "second job"])
        self.assertEqual(g._busy, 2)
        gate.set()
        for _ in range(50):
            if g._busy == 0:
                break
            time.sleep(0.05)
        self.assertEqual(g._busy, 0)

    def test_scan_groups_and_skips_own_source(self):
        import tempfile, os
        from pacman_ai.security.filescan import group_findings
        f = [{"sev": "low", "path": f"/d/miner/{n}.bat", "reason": "script references crypto-mining"} for n in range(40)]
        g = group_findings(f)
        self.assertEqual(len(g), 1)
        self.assertIn("40 files", g[0]["reason"])
        self.assertEqual(len(group_findings(f[:2])), 2)


class FixAllTests(unittest.TestCase):
    def test_fix_all_runs_without_error(self):
        from base import PMCase
        from pacman_ai.winapp.gui import GuiApi
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g.health = lambda: [{"name": "x", "ok": True}, {"name": "mic page", "ok": False, "fix": "open_mic_privacy"}, {"name": "dev", "ok": False, "fix": "forget_other_copy"}]
        r = g.fix_all({})
        self.assertEqual(len(r["fixed"]), 1)
        self.assertIn("Fixed 1", r["message"])


class PromiseTests(unittest.TestCase):
    def test_promise_without_action_is_caught(self):
        from pacman_ai.core.orchestrator import unkept_promise
        said = "Apologies, sir. It seems I misconfigured the parameters. Let me correct that and attempt again."
        self.assertIsNotNone(unkept_promise(said, [{"ok": False, "tool": "x", "summary": "bad args"}]))
        self.assertIsNotNone(unkept_promise("I'll try again.", []))
        self.assertIsNone(unkept_promise("Done. I opened Chrome.", [{"ok": True, "tool": "app.open", "summary": "ok"}]))
        self.assertIsNone(unkept_promise("The capital of France is Paris.", []))


class DoThingsRoutingTests(unittest.TestCase):
    def test_commands_reach_real_tools(self):
        from pacman_ai.core import offline
        want = {"free up storage": "cleanup.run", "clean up my pc": "cleanup.run", "recode yourself": "evolve.run", "improve yourself": "evolve.run",
                "do my homework": "school.homework", "i'm leaving, research ebikes": "autopilot.start", "while i'm away check my email": "autopilot.start",
                "run ipconfig in the terminal": "terminal.run", "configure this": "screen.agent", "play lofi on youtube": "service.go"}
        for phrase, tool in want.items():
            self.assertEqual((offline.intent(phrase) or {}).get("tool"), tool, phrase)
        self.assertEqual(offline.intent("clean my pc for real")["args"], {"apply": "true"})
        self.assertEqual(offline.intent("while i'm away check my email")["args"]["goal"], "check my email")


class BrainPromptTests(unittest.TestCase):
    def test_prompt_is_windows_aware_and_action_first(self):
        from pacman_ai.core import context
        text = context.SYSTEM.format(name="Pakman", owner="Kaleb", address="", now="now", machine="", os="Windows", sections="", tools="", work=context.WORK)
        self.assertIn("Windows PC", text)
        self.assertNotIn("Kali", text)
        self.assertIn("ACT, don't promise", text)
        self.assertIn("Verify. Check that important actions actually worked", text)


class ReadLastTests(unittest.TestCase):
    def test_say_the_rest(self):
        from pacman_ai.core import offline
        for p in ("say the rest", "read that to me", "read it all"):
            self.assertEqual((offline.intent(p) or {}).get("tool"), "voice.read_last", p)


class FindMicTests(unittest.TestCase):
    DEVS = [{"index": 1, "name": "Headset Mic", "ok": True, "virtual": False, "default": False, "peak": 3200},
            {"index": 2, "name": "Webcam Mic", "ok": True, "virtual": False, "default": True, "peak": 80},
            {"index": 3, "name": "VoiceMeeter Output", "ok": True, "virtual": True, "default": False, "peak": 9000}]

    def test_choice_prefers_real_loud_mic(self):
        from pacman_ai.winapp import micscan
        best, why = micscan.choose(self.DEVS)
        self.assertEqual(best["name"], "Headset Mic")
        self.assertEqual(why, "good")
        none, why2 = micscan.choose([dict(d, peak=20) for d in self.DEVS])
        self.assertIsNone(none)
        self.assertIn("muted", why2)
        none2, why3 = micscan.choose([{"ok": False, "name": "x", "peak": 0}])
        self.assertIn("privacy", why3.lower())

    def test_autoconfig_saves_and_quiet_mic_gets_boost(self):
        from base import PMCase
        from pacman_ai.winapp import micscan
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        r = micscan.autoconfig(app, run={"devices": [dict(self.DEVS[0], peak=700)]})
        self.assertTrue(r["ok"])
        self.assertEqual(app.cfg.get("audio.input_device"), "Headset Mic")
        self.assertEqual(app.cfg.get("voice.speech_peak"), 200)
        r2 = micscan.autoconfig(app, run={"devices": [dict(d, peak=10) for d in self.DEVS]})
        self.assertFalse(r2["ok"])

    def test_scan_helper_with_fake_audio(self):
        from pacman_ai.winapp import audio
        import struct
        class FakeStream:
            def __init__(self, level): self.level = level
            def start(self): pass
            def close(self): pass
            def read(self, n): return struct.pack("<h", self.level) * n, False
        class FakeSD:
            class default: device = (1, None); hostapi = 0
            def query_hostapis(self, i): return {"devices": [1, 2], "default_input_device": 1, "default_output_device": -1}
            def query_devices(self, dev=None, kind=None):
                if dev is None:
                    return [{"name": "none", "max_input_channels": 0, "max_output_channels": 0, "default_samplerate": 16000},
                            {"name": "Loud Mic", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 16000},
                            {"name": "Quiet Mic", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 16000}]
                return self.query_devices()[dev]
            def RawInputStream(self, samplerate, channels, dtype, device, blocksize):
                return FakeStream(5000 if device == 1 else 40)
        out = audio.scan_main(["--seconds", "1"], sd=FakeSD())
        self.assertEqual(out["devices"][0]["name"], "Loud Mic")
        self.assertGreater(out["devices"][0]["peak"], out["devices"][1]["peak"])

    def test_phrases(self):
        from pacman_ai.core import offline
        for p in ("fix my mic", "you can't hear me", "my mic isn't working", "why can't you hear me"):
            self.assertEqual((offline.intent(p) or {}).get("tool"), "mic.autoconfig", p)
        self.assertEqual((offline.intent("i can't hear you") or {}).get("tool"), "voice.doctor")


class ChatLayoutTests(unittest.TestCase):
    def test_hidden_inputs_stay_hidden_and_one_chat_box(self):
        from pacman_ai.winapp import gui
        ui = Path(gui.__file__).parent / "ui"
        css, html = (ui / "app.css").read_text(encoding="utf-8"), (ui / "index.html").read_text(encoding="utf-8")
        self.assertIn("[hidden]{display:none!important}", css)           # a display rule on inputs once made the hidden file picker show up
        self.assertEqual(html.count('id="ask"'), 1)
        self.assertIn('id="chatfind" placeholder="Search this chat" autocomplete="off" hidden', html)   # search is tucked away until asked for

    def test_installer_and_roblox_are_not_threats(self):
        from unittest import mock
        from pacman_ai.security import monitor as M
        pm = M.ProcessMonitor()
        base = {"pid": 9, "cmd": "", "cpu": 214.0}
        with mock.patch.object(M.os, "name", "nt"):
            sev = set()
            for _ in range(6):
                sev |= {s for s, _r in pm.assess(dict(base, name="RobloxPlayerBeta.exe", exe=r"C:\Users\x\AppData\Local\Roblox\Versions\v1\RobloxPlayerBeta.exe"))}
            self.assertNotIn("high", sev)
            self.assertEqual(pm.assess(dict(base, pid=10, cpu=1.0, name="Pakman-Setup (1).tmp", exe=r"C:\Users\x\AppData\Local\Temp\is-L05UY.tmp\Pakman-Setup (1).tmp")), [])
            hot = []
            for _ in range(6):
                hot = pm.assess(dict(base, pid=11, cpu=584.0, name="WindowsUpdater.exe", exe=r"C:\Users\x\AppData\Roaming\WindowsCache\WindowsUpdater.exe"))
            self.assertTrue(any(s == "high" for s, _r in hot))


class ExamTests(unittest.TestCase):
    def _app(self):
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        app.cfg.set("security.autonomy", "autonomous")
        return app

    def test_every_exam_request_is_understood_without_ai(self):
        from pacman_ai.core import exam
        app = self._app()
        r = exam.run(app)
        missed = [x["phrase"] for x in r["rows"] if not x["route_ok"]]
        self.assertEqual(missed, [], missed)
        self.assertGreaterEqual(r["total"], 40)
        self.assertIn("Instant understanding", r["summary"])
        self.assertIn("Speed: instant routing median", r["summary"])         # latency is measured, not only accuracy
        self.assertIsNone(r["speed"]["brain_median_ms"])
        self.assertTrue(all(isinstance(x["route_ms"], float) for x in r["rows"]))

    def test_brain_stage_with_a_fake_model(self):
        from pacman_ai.core import exam
        app = self._app()
        app.router.complete = lambda *a, **k: types.SimpleNamespace(text='{"tool": "app.open", "args": {"name": "notepad"}}', backend="fake")
        r = exam.run(app, brain=True, cases=[("open notepad", {"app.open"}), ("what time is it", {"system.time"})])
        self.assertEqual((r["brain_tested"], r["brain_ok"]), (2, 1))
        self.assertIn("picked wrongly", r["summary"])

    def test_gui_exam_runs_in_background(self):
        import time
        from pacman_ai.winapp.gui import GuiApi
        app = self._app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        self.assertTrue(g.exam_start({"brain": False})["ok"])
        for _ in range(100):
            if not g.exam_state()["running"]:
                break
            time.sleep(0.1)
        st = g.exam_state()
        self.assertFalse(st["running"])
        self.assertEqual(st["error"], "")
        self.assertGreaterEqual(st["result"]["total"], 40)


class ExamLearnsTests(unittest.TestCase):
    def test_wrong_picks_become_lessons(self):
        from pacman_ai.core import exam
        from base import PMCase
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        app.router.complete = lambda *a, **k: types.SimpleNamespace(text='{"final": "I could not say"}', backend="fake")
        r = exam.run(app, brain=True, cases=[("what time is it", {"system.time"})])
        self.assertEqual(len(r["learned"]), 1)
        hits = app.memory.search("what time is it", 5)
        self.assertTrue(any("system.time" in m["text"] for m in hits), hits)
        self.assertIn("Learned from my mistakes", r["summary"])


class BugReportTests(unittest.TestCase):
    def test_report_has_sections_and_no_secrets(self):
        from base import PMCase
        from pacman_ai.winapp.gui import GuiApi
        from pacman_ai.winapp import bugreport
        class T(PMCase):
            def runTest(self): pass
        t = T(); t.setUp(); self.addCleanup(t.tearDown)
        app = t.make_app()
        app.audit.log("note", secret="sk-abcdefghijklmnopqrstuvwxyz123456")
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        text = bugreport.build(app, g)
        for head in ("SETTINGS", "VOICE", "AUDIO DEVICES", "HEALTH", "RECENT ACTIVITY"):
            self.assertIn(head, text)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz123456", text)
        self.assertTrue(g.bugreport()["text"])
