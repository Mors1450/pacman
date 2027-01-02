"""The user's audio report: 'do not report a microphone or speaker as working just because the device appears in a list'.
FakeHooks are a labelled mock of the hardware; each case is a situation from the report."""
from unittest import mock

from base import PMCase
from pacman_ai.winapp import audio
from pacman_ai.winapp.audiocheck import AudioCheck, peak_of

SPEECH = audio.tone_bytes(rate=16000, secs=3.0, volume=0.3)


class FakeHooks:
    def __init__(self, ins=("Mic (ME6S)",), outs=("Speakers (Pebble V3)",), pcm=SPEECH, words="testing one two three",
                 tone=(0, {"bytes": 26000, "seconds": 0.6, "device": "Speakers (Pebble V3)"}), speech=("piper", 60000, ""), stop=(0.12, "")):
        self.ins, self.outs, self.pcm, self.words, self.tone, self.speech, self.stop = ins, outs, pcm, words, tone, speech, stop

    def devices(self):
        return {"inputs": [{"name": n, "virtual": False} for n in self.ins], "outputs": [{"name": n, "virtual": False} for n in self.outs]}

    def record(self, secs):
        return (self.pcm, "") if self.pcm else (b"", "the recorder gave no audio at all")

    def recognise(self, pcm):
        return self.words

    def play_tone(self):
        return self.tone

    def speech_audio(self, text):
        return self.speech

    def interrupt(self):
        return self.stop


class AudioCheckSteps(PMCase):
    def run_with(self, **kw):
        ac = AudioCheck(self.make_app(), hooks=FakeHooks(**kw))
        return {s["n"]: s for s in ac.run()}, ac

    def test_everything_working(self):
        r, ac = self.run_with()
        self.assertEqual([r[i]["status"] for i in range(1, 10)], ["pass"] * 9)
        self.assertIn("testing one two three", r[5]["detail"])
        self.assertIn("Pebble V3", r[7]["detail"])
        self.assertIn("0.12", r[9]["detail"])
        self.assertIn("OK 1.", ac.text())

    def test_a_listed_mic_that_records_nothing_fails(self):
        r, _ = self.run_with(pcm=b"")
        self.assertEqual(r[1]["status"], "pass")                  # it IS in the list...
        self.assertEqual(r[2]["status"], "fail")                  # ...but it does not work, and we say so
        self.assertEqual(r[5]["status"], "skip")

    def test_silent_mic_is_caught(self):
        r, _ = self.run_with(pcm=b"\x00\x00" * 48000)
        self.assertEqual(r[3]["status"], "pass")
        self.assertEqual(r[4]["status"], "fail")
        self.assertIn("muted", r[4]["detail"])

    def test_piper_making_no_sound_is_caught(self):
        r, _ = self.run_with(speech=("piper", 0, "Failed to load voice"))
        self.assertEqual(r[8]["status"], "fail")
        self.assertIn("Failed to load voice", r[8]["detail"])

    def test_no_speaker_accepted_sound(self):
        r, _ = self.run_with(tone=(2, {}))
        self.assertEqual(r[7]["status"], "fail")

    def test_slow_interruption_is_a_warning(self):
        r, _ = self.run_with(stop=(1.4, ""))
        self.assertEqual(r[9]["status"], "warn")

    def test_misheard_test_phrase(self):
        r, _ = self.run_with(words="an air drops")
        self.assertEqual(r[5]["status"], "warn")

    def test_no_microphone(self):
        r, _ = self.run_with(ins=())
        self.assertEqual([r[i]["status"] for i in (1, 2, 3, 4, 5)], ["fail", "skip", "skip", "skip", "skip"])

    def test_peak(self):
        self.assertGreater(peak_of(SPEECH), 5000)
        self.assertEqual(peak_of(b""), 0)

    def test_phrase_and_tool(self):
        from pacman_ai.core import offline
        for p in ("run an audio check", "check my audio", "test my mic and speakers"):
            self.assertEqual(offline.intent(p)["tool"], "audio.check", p)


@__import__("unittest").skipUnless(__import__("os").name == "nt", "real Windows audio stack")
class RealWindowsAudioCheck(PMCase):
    """Runs on the Windows CI machine (no speakers or mic there, so hardware steps are expected to FAIL honestly)."""
    def test_real_check_completes_and_never_passes_hardware_it_does_not_have(self):
        import importlib.util
        import time
        if importlib.util.find_spec("sounddevice") is None:
            self.skipTest("sounddevice is not installed in this Python environment; the packaged app bundles it")
        app = self.make_app()
        app.cfg.set("voice.force_windows_voice", True)
        ac = AudioCheck(app)
        ac.hooks.record = lambda secs: (b"", "no mic on the test machine")     # don't sit waiting for a mic that isn't there
        t0 = time.time()
        steps = {s["n"]: s for s in ac.run()}
        self.assertLess(time.time() - t0, 120)
        self.assertTrue(all(s["status"] for s in steps.values()), steps)
        print("\n" + ac.text())
        if not ac.hooks.devices().get("outputs"):
            self.assertNotEqual(steps[6]["status"], "pass")
        self.assertEqual(steps[8]["status"], "pass", steps[8])                 # the Windows voice really renders speech audio


class Diagnostics(PMCase):
    def test_one_click_report_has_crashes_and_ears(self):
        from pacman_ai import paths
        from pacman_ai.winapp import bugreport
        paths.file("crash.log").write_text("=== x ===\nRuntimeError: boom\n", encoding="utf-8")
        app = self.make_app()
        from pacman_ai.interface.voice import Voice
        app.voice = Voice(app.cfg, lambda *_: None)
        text = bugreport.build(app)
        self.assertIn("RuntimeError: boom", text)
        self.assertIn("EARS", text)
        self.assertIn("mic restarts: 0", text)

    def test_windows_app_records_crashes(self):
        import inspect
        from pacman_ai.winapp import launcher
        self.assertIn("install_crash_handlers", inspect.getsource(launcher.main))


class LectureWav(PMCase):
    """'record this lecture' on Windows: the helper writes a WAV that is valid even if it is stopped abruptly."""
    def test_wav_stays_valid_while_growing(self):
        import tempfile
        import wave
        from pacman_ai.winapp.audio import WavFile
        path = tempfile.mktemp(suffix=".wav")
        w = WavFile(path, 16000)
        w.write(b"\x01\x00" * 16000)
        w._last = 0
        w.flush()                                     # what a recording looks like when it's killed right here
        with wave.open(path, "rb") as r:
            self.assertEqual((r.getframerate(), r.getnchannels(), r.getnframes()), (16000, 1, 16000))
        w.write(b"\x01\x00" * 8000)
        w.close()
        with wave.open(path, "rb") as r:
            self.assertEqual(r.getnframes(), 24000)

    def test_windows_uses_pakmans_own_recorder(self):
        from pacman_ai.intel import lectures
        with mock.patch.object(lectures.os, "name", "nt"):
            argv = lectures.default_recorder("C:/x/1.wav", 60)
        self.assertIn("record-wav", argv)
        self.assertIn("C:/x/1.wav", argv)


class SapiSpeechTestQuoting(PMCase):
    """MOCK subprocess (unit): the SAPI speech test survives a user folder with an apostrophe and sends the text as UTF-8."""

    def test_apostrophe_in_the_temp_folder(self):
        import tempfile
        from unittest import mock
        from pacman_ai.winapp import audiocheck
        ac = audiocheck.Hooks(self.make_app())
        seen = {}

        def fake_run(argv, **kw):
            seen["ps"], seen["input"] = argv[-1], kw.get("input")
            return mock.Mock(stdout=b"", stderr=b"", returncode=0)
        folder = tempfile.mkdtemp(prefix="O'Brien-")
        with mock.patch.object(ac, "voice", lambda: mock.Mock(engine=lambda: "sapi")), \
                mock.patch.object(audiocheck.tempfile, "gettempdir", lambda: folder), \
                mock.patch.object(audiocheck.subprocess, "run", fake_run):
            ac.speech_audio("caf\u00e9")
        self.assertIn("O''Brien-", seen["ps"])                          # doubled: a valid PowerShell single-quoted string
        self.assertNotIn("O'Brien-", seen["ps"].replace("O''Brien-", ""))
        self.assertIn("InputEncoding=[Text.Encoding]::UTF8", seen["ps"])
        self.assertEqual(seen["input"], "caf\u00e9".encode("utf-8"))
