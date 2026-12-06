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


if __name__ == "__main__":
    unittest.main()
