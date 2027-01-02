"""Pakman's British default voice, delivery profiles, pronunciation, honest fallback and recovery (interface/voiceprofile.py,
interface/voice.py, the Voice page API).

Speech engines are stood in by labelled fakes here (MOCK Popen / voice files without real model weights): these tests prove the
choices Pakman makes - which voice, which accent, which command, what is reported. Real synthesis is proven separately:
the installed app's self-test synthesises with the bundled British Piper voice and Vosk recognises it (CI-Windows e2e), and
RealWindowsSpeech below renders a Windows voice to a WAV file through the SSML path on the CI runner."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase

from pacman_ai.interface import voiceprofile as VP


def fake_voice(folder, vid, code=None):
    """A Piper voice as Pakman sees it on disk: model file + settings file (no real weights: MOCK)."""
    p = Path(folder) / f"{vid}.onnx"
    p.write_bytes(b"x")
    conf = {"audio": {"sample_rate": 22050}, "inference": {"noise_scale": 0.5, "length_scale": 1.0, "noise_w": 0.333}}
    if code is not None:
        conf["language"] = {"code": code}
    Path(str(p) + ".json").write_text(json.dumps(conf), encoding="utf-8")
    return str(p)


class Profiles(unittest.TestCase):
    def test_british_default_is_preferred_then_british_quality_then_others(self):
        d = tempfile.mkdtemp()
        us, gb_hi, alan = fake_voice(d, "en_US-ryan-high", "en_US"), fake_voice(d, "en_GB-cori-high", "en_GB"), fake_voice(d, "en_GB-alan-medium", "en_GB")
        self.assertEqual(VP.rank([us, gb_hi, alan]), [alan, gb_hi, us])
        self.assertEqual(VP.rank([us, gb_hi]), [gb_hi, us])                           # default missing: another British voice first
        self.assertEqual(VP.voice_locale(alan), "en_GB")
        odd = fake_voice(d, "en_GB-mystery-medium", "en_US")                             # the voice's own settings file wins over its name
        self.assertEqual(VP.voice_locale(odd), "en_US")

    def test_delivery_profiles_keep_one_voice_and_follow_the_moment(self):
        self.assertEqual(VP.choose("Warning: malware was found in Downloads.").name, "urgent")
        self.assertEqual(VP.choose("Don't worry, your files are safe.").name, "reassuring")
        self.assertEqual(VP.choose("Hello! Good to see you.").name, "casual")
        long = ("The build failed because the tests ran out of memory. Therefore the installer was not made. However the code "
                "itself compiled, which means the fix is in the test settings, first the memory limit and second the timeout.")
        self.assertEqual(VP.choose(long).name, "analytical")
        self.assertEqual(VP.choose("Your next meeting is at three.").name, "normal")
        self.assertEqual(VP.choose("Warning: malware.", setting="reassuring").name, "reassuring")   # a fixed setting wins
        self.assertEqual(VP.choose("Fine.", hint="urgent").name, "urgent")                         # then the caller's hint
        for p in VP.PROFILES.values():                                              # nudges, never a different person
            self.assertTrue(0.85 <= p.speed <= 1.15 and 0.5 <= p.pause <= 1.4 and 0.85 <= p.volume <= 1.0 and 0.8 <= p.expressive <= 1.2, p)

    def test_speakable_text_british_style(self):
        lex = VP.load_lexicon("Pakman = Pack-man\nSQL = sequel\n<bad> = x\nnoequals")
        self.assertEqual(lex, {"Pakman": "Pack-man", "SQL": "sequel"})
        s = VP.speakable("On 2026-12-18 Pakman v4.2 used 85% of the GPU at 3.2GHz, e.g. for SQL; pages 3-5 & order 12-345.", lex)
        self.assertEqual(s, "On 18 December 2026 Pack-man version 4 point 2 used 85 per cent of the G P U at 3.2 gigahertz, "
                            "for example for sequel; pages 3 to 5 and order 12-345.")
        self.assertEqual(VP.speakable("pakman"), "pakman")                          # lexicon keys with capitals are case-sensitive
        self.assertEqual(VP.speakable("pakman", {"pakman": "pack man"}), "pack man")


class EngineChoices(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        from pacman_ai import paths
        self.vdir = paths.home() / "voices"
        self.vdir.mkdir(parents=True, exist_ok=True)

    def voice(self):
        from pacman_ai.interface.voice import Voice
        v = Voice(self.app.cfg, lambda *_: None, bus=mock.Mock(), notifier=mock.Mock())
        v._piper_bin = lambda: ["piper"]
        v._player = lambda rate, volume=1.0: ["play", str(rate), f"{volume:.2f}"]
        return v

    def test_british_is_the_actual_default(self):
        fake_voice(self.vdir, "en_US-ryan-high", "en_US")
        fake_voice(self.vdir, "en_GB-alan-medium", "en_GB")
        v = self.voice()
        st = v.voice_status()
        self.assertEqual((st["engine"], st["voice"], st["accent"], st["british"], st["is_default"]), ("piper", "en_GB-alan-medium", "en_GB", True, True))
        self.assertEqual(st["fallback"], "")
        self.assertEqual(self.app.cfg.get("voice.default_voice"), "en_GB-alan-medium")
        self.assertEqual(self.app.cfg.get("voice.accent"), "en_GB")

    def test_missing_british_voice_is_reported_once_never_silent(self):
        fake_voice(self.vdir, "en_US-ryan-high", "en_US")
        v = self.voice()
        st = v.voice_status()
        self.assertEqual(st["voice"], "en_US-ryan-high")
        self.assertIn("isn't installed", st["fallback"])
        self.assertIn("American English", st["fallback"])
        with mock.patch.object(v, "_say_now", lambda t: None):
            v.speak("Hello there, how are you today?")
            v.speak("And another sentence for you now.")
        said = [c for c in v.bus.publish.call_args_list if c.args[0] == "voice_fallback"]
        self.assertEqual(len(said), 1)                                               # reported once, not on every sentence
        v.notifier.send.assert_called_once()

    def test_an_explicit_choice_is_respected_and_labelled_not_alarmed(self):
        fake_voice(self.vdir, "en_US-ryan-high", "en_US")
        fake_voice(self.vdir, "en_GB-alan-medium", "en_GB")
        self.app.cfg.set("voice.piper_voice", "en_US-ryan-high")
        st = self.voice().voice_status()
        self.assertEqual(st["voice"], "en_US-ryan-high")
        self.assertEqual(st["fallback"], "")
        self.assertIn("You chose en_US-ryan-high", st["note"])

    def test_windows_voice_fallback_says_which_accent(self):
        v = self.voice()
        v.piper_model = lambda: None
        Voice = type(v)
        with mock.patch.object(Voice, "_sapi_cache", (time.time(), [{"name": "Microsoft David", "culture": "en-US", "gender": "Male"}])):
            st = v.voice_status()
            self.assertEqual(st["engine"], "sapi")
            self.assertIn("Microsoft David (American English)", st["fallback"])
        with mock.patch.object(Voice, "_sapi_cache", (time.time(), [{"name": "Microsoft David", "culture": "en-US", "gender": "Male"},
                                                                    {"name": "Microsoft George", "culture": "en-GB", "gender": "Male"}])):
            st = v.voice_status()
            self.assertEqual((st["voice"], st["british"], st["fallback"]), ("Microsoft George", True, ""))

    def test_delivery_shapes_the_piper_command_around_the_voice(self):
        model = fake_voice(self.vdir, "en_GB-alan-medium", "en_GB")
        v = self.voice()
        cmd, player = v._tts_cmds("hi")                                              # normal: the voice's own defaults
        self.assertNotIn("--noise_scale", cmd)
        self.assertEqual(cmd[cmd.index("--sentence_silence") + 1], "0.14")
        v._delivery = (v._gen, VP.PROFILES["urgent"])
        cmd, player = v._tts_cmds("hi")
        self.assertEqual(cmd[cmd.index("--length_scale") + 1], f"{1 / 1.12:.2f}")
        self.assertEqual(float(cmd[cmd.index("--sentence_silence") + 1]), round(0.14 * 0.55, 6))
        self.assertEqual(cmd[cmd.index("--noise_scale") + 1], f"{0.5 * 0.95:.3f}")   # from the voice's own settings
        self.assertEqual(cmd[cmd.index("--model") + 1], model)                       # same voice
        v._delivery = (v._gen, VP.PROFILES["reassuring"])
        self.assertEqual(v._tts_cmds("hi")[1][2], "0.90")                             # softer

    def test_profile_and_dictionary_persist_and_shape_what_is_said(self):
        from pacman_ai.winapp.gui import coerce
        self.app.cfg.set("voice.delivery", coerce("voice.delivery", "professional"))
        self.app.cfg.set("voice.pronunciations", coerce("voice.pronunciations", "Pakman = Pack-man"))
        with self.assertRaises(ValueError):
            coerce("voice.delivery", "sarcastic")
        app2 = self.make_app()                                                       # restart: same data folder
        self.assertEqual(app2.cfg.get("voice.delivery"), "professional")
        fake_voice(self.vdir, "en_GB-alan-medium", "en_GB")
        from pacman_ai.interface.voice import Voice
        v = Voice(app2.cfg, lambda *_: None)
        queued = []
        v._q.put = lambda item: queued.append(item[1])
        v._speaker = mock.Mock(is_alive=lambda: True)
        v.speak("Pakman finished at 50% on 2026-01-02.")
        self.assertEqual(queued, ["Pack-man finished at 50 per cent on 2 January 2026."])
        self.assertEqual(v._delivery[1].name, "professional")

    def test_a_repeated_streamed_sentence_is_said_once(self):
        fake_voice(self.vdir, "en_GB-alan-medium", "en_GB")
        v = self.voice()
        queued = []
        v._q.put = lambda item: queued.append(item[1])
        v._speaker = mock.Mock(is_alive=lambda: True)
        v.speak("The download finished successfully.")
        v.speak("The download finished successfully.")                                # a streaming glitch
        v.speak("Shall I open it for you now?")
        self.assertEqual(queued, ["The download finished successfully.", "Shall I open it for you now?"])
        v.shut_up()                                                                  # a new turn may say it again
        v.speak("The download finished successfully.")
        self.assertEqual(queued[-1], "The download finished successfully.")

    def test_piper_crash_falls_back_and_recovers_later(self):
        fake_voice(self.vdir, "en_GB-alan-medium", "en_GB")
        v = self.voice()
        self.assertEqual(v.engine(), "piper")
        v.piper_failures = 2
        v._piper_retry_at = time.time() + 300
        Voice = type(v)
        with mock.patch.object(Voice, "_sapi_cache", (time.time(), [{"name": "Microsoft Hazel", "culture": "en-GB", "gender": "Female"}])):
            self.assertEqual(v.engine(), "sapi")
            st = v.voice_status()
            self.assertIn("made no sound twice", st["fallback"])
            self.assertFalse(st["healthy"])
        v._piper_retry_at = time.time() - 1                                         # five minutes later
        self.assertEqual(v.engine(), "piper")
        self.assertEqual(v.piper_failures, 1)                                       # one more failure disables it again

    def test_interrupt_cancels_queue_and_a_fast_follow_up_is_kept(self):
        fake_voice(self.vdir, "en_GB-alan-medium", "en_GB")
        v = self.voice()
        said, gate = [], __import__("threading").Event()

        def slow(t):
            said.append(t)
            gate.wait(2)
        v._say_now = slow
        v.speak("First sentence of a long answer here. Second sentence of a long answer here. Third sentence of the answer here.")
        deadline = time.time() + 3
        while not said and time.time() < deadline:
            time.sleep(0.01)
        v.shut_up()                                                                  # you talk over Pakman
        gate.set()
        v.speak("Sure, the weather in London is mild today.")                         # your follow-up's answer
        deadline = time.time() + 3
        while len(said) < 2 and time.time() < deadline:
            time.sleep(0.01)
        time.sleep(0.3)
        self.assertEqual(said[0], "First sentence of a long answer here.")
        self.assertEqual(said[1:], ["Sure, the weather in London is mild today."])   # nothing old revived, nothing new dropped

    def test_windows_pitch_goes_through_ssml_and_text_stays_data(self):
        from pacman_ai.interface.voice import sapi_command
        cmd = sapi_command(1.0, 80, "", pitch=4)
        script = cmd[-1]
        self.assertIn("SpeakSsml", script)
        self.assertIn("pitch='+12%'", script)
        self.assertIn("SecurityElement]::Escape($t)", script)                        # the spoken text is escaped inside PowerShell
        self.assertNotIn("SpeakSsml", sapi_command(1.0, 80, "")[-1])                # no pitch: plain Speak


class VoicePage(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        import types
        from pacman_ai.winapp.gui import GuiApi
        self.gui = GuiApi(self.app, types.SimpleNamespace(), on_quit=lambda: None)

    def test_voice_page_reports_real_status_and_preview_is_honest(self):
        from pacman_ai.interface.voice import Voice
        with mock.patch.object(Voice, "_sapi_cache", (time.time(), [{"name": "Microsoft David", "culture": "en-US", "gender": "Male"}])), \
                mock.patch("subprocess.run", side_effect=OSError("no powershell here")):
            d = self.gui.voices()
            st = d["status"]
            self.assertIn(st["engine"], ("piper", "sapi"))
            for k in ("voice", "accent_name", "default_installed", "compute", "healthy", "last_error", "speaking", "listening", "fallback"):
                self.assertIn(k, st)
            self.assertFalse(st["default_installed"])                                  # nothing bundled in a test data folder
            r = self.gui.test({"kind": "preview"})
        self.assertFalse(r["ok"])
        self.assertIn("British voice isn't installed", r["error"])
        r = self.gui.test({"kind": "conversation"})
        self.assertFalse(r["ok"])
        self.assertIn("Always listening", r["error"])

    def test_page_shows_the_voice_card(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception:  # noqa: BLE001
            self.skipTest("playwright is not installed")
        from pacman_ai.interface.hud import HudServer
        from pacman_ai import paths
        (paths.home() / "voices").mkdir(parents=True, exist_ok=True)
        fake_voice(paths.home() / "voices", "en_US-ryan-high", "en_US")
        self.app.voice = None
        from pacman_ai.interface.voice import Voice
        self.app._tts = Voice(self.app.cfg, lambda *_: None)                          # MOCK engine binaries: Piper "present"
        self.app._tts._piper_bin = lambda: ["piper"]
        self.app._tts._player = lambda rate, volume=1.0: ["play"]
        hud = HudServer(self.app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        from pacman_ai.winapp.gui import GuiApi
        GuiApi(self.app, hud, on_quit=lambda: None)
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
            p.click(".navset:has([data-tab=voice]) .navhead"); p.click("[data-tab=voice]")   # the rail: open the group, then the page
            end = time.time() + 20
            while time.time() < end and p.inner_text("#vs-voice") in ("…", ""):
                time.sleep(0.2)
            self.assertIn("en_US-ryan-high", p.inner_text("#vs-voice"))
            self.assertIn("American English", p.inner_text("#vs-accent"))
            self.assertIn("No – en_GB-alan-medium is missing", p.inner_text("#vs-installed"))
            self.assertTrue(p.is_visible("#vs-fallback"))
            self.assertIn("isn't installed", p.inner_text("#vs-fallback"))
            self.assertEqual(p.input_value("#s-voice\\.delivery"), "auto")
            self.assertEqual(errs, [])
            b.close()


@unittest.skipUnless(os.name == "nt", "real Windows speech")
class RealWindowsSpeech(unittest.TestCase):
    """CI-Windows: the Windows voices are really listed, and the SSML (pitch) path really renders audio."""
    def test_list_voices_and_render_ssml_to_a_wav(self):
        import subprocess
        from pacman_ai.interface.voice import Voice
        Voice._sapi_cache = (0.0, [])
        voices = Voice.sapi_voices(Voice.__new__(Voice))
        self.assertTrue(voices, "Windows reported no voices")
        self.assertTrue(all(v.get("name") and v.get("culture") for v in voices), voices)
        print("\nWindows voices on this machine:", [(v["name"], v["culture"]) for v in voices])
        out = os.path.join(tempfile.mkdtemp(), "ssml.wav")
        script = ("Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                  f"$s.SetOutputToWaveFile('{out}');$x=[Security.SecurityElement]::Escape('Good evening & welcome <home>.');"
                  "$s.SpeakSsml(\"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='$($s.Voice.Culture.Name)'>"
                  "<prosody pitch='+12%'>$x</prosody></speak>\");$s.Dispose()")
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertGreater(os.path.getsize(out), 10_000)
