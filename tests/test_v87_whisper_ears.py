"""Accurate ears: the user's logs are full of Vosk mishearings ("An air drops.") that Pakman then acted on.
Fakes are labelled: the Whisper model and Vosk are replaced; the bundled model itself is checked by the Windows build."""
import json
import sys
import threading
import time
import types

from base import PMCase
from pacman_ai.interface.stt import HALLUCINATIONS, WhisperEars, pick
from pacman_ai.interface.voice import Voice
from test_v82_voice_pipeline import fake_vosk

SPEECH = (b"\x10\x27" + b"\xf0\xd8") * 16000          # 2 s of loud audio (peak 10000)


class FakeModel:
    """Mock of faster_whisper.WhisperModel."""
    def __init__(self, text):
        self.text, self.calls = text, []

    def transcribe(self, audio, **kw):
        self.calls.append((len(audio), kw))
        return iter([types.SimpleNamespace(text=" " + self.text)]), None


class Ears(PMCase):
    def test_hears_speech_and_ignores_silence_and_hallucinations(self):
        app = self.make_app()
        m = FakeModel("open spotify")
        e = WhisperEars(app.cfg, factory=lambda: m)
        self.assertEqual(e.hear(SPEECH), "open spotify")
        self.assertEqual(m.calls[0][1]["language"], "en")
        self.assertEqual(e.hear(b"\x00\x00" * 32000), "")                       # silence never reaches Whisper
        m.text = "Thank you."
        self.assertEqual(e.hear(SPEECH), "")                                     # Whisper's classic "heard" silence
        self.assertTrue(HALLUCINATIONS.match("Thanks for watching!"))
        app.cfg.set("voice.stt_engine", "vosk")
        m.text = "open spotify"
        self.assertEqual(e.hear(SPEECH), "")                                     # switched off

    def test_pick(self):
        self.assertEqual(pick("an air drops", "Open AirDrop."), "Open AirDrop.")
        self.assertEqual(pick("open chrome", "..."), "open chrome")
        self.assertEqual(pick("open chrome", ""), "open chrome")

    def test_missing_whisper_is_reported_not_fatal(self):
        app = self.make_app()
        e = WhisperEars(app.cfg)
        if e.available():                                                         # (only where faster-whisper + a model exist)
            return
        self.assertTrue(e.error)
        self.assertEqual(e.hear(SPEECH), "")



    def test_low_confidence_or_no_speech_segments_fall_back_instead_of_becoming_commands(self):
        app = self.make_app()
        for segment in (
            types.SimpleNamespace(text=" open chrome", no_speech_prob=0.92, avg_logprob=-0.2),
            types.SimpleNamespace(text=" open chrome", no_speech_prob=0.05, avg_logprob=-1.8),
        ):
            model = FakeModel("open chrome")
            model.transcribe = lambda audio, **kw: (iter([segment]), None)
            ears = WhisperEars(app.cfg, factory=lambda: model)
            self.assertEqual(ears.hear(SPEECH), "")

    def test_good_segment_metadata_is_accepted(self):
        app = self.make_app()
        model = FakeModel("open spotify")
        model.transcribe = lambda audio, **kw: (iter([types.SimpleNamespace(
            text=" open spotify", no_speech_prob=0.02, avg_logprob=-0.25
        )]), None)
        ears = WhisperEars(app.cfg, factory=lambda: model)
        self.assertEqual(ears.hear(SPEECH), "open spotify")

class LoopUsesWhisper(PMCase):
    def test_pakman_acts_on_what_whisper_heard(self):
        sys.modules["vosk"] = fake_vosk({14: json.dumps({"text": "an air drops"})})          # a 0.7 s request
        self.addCleanup(sys.modules.pop, "vosk", None)
        app = self.make_app()
        heard = []
        v = Voice(app.cfg, heard.append)
        v._model_path = lambda: "/fake"
        script = ("import sys,struct,time\nwhile True:\n    sys.stdout.buffer.write(struct.pack('<h',9000)*800+struct.pack('<h',-9000)*800); "
                  "sys.stdout.buffer.flush(); time.sleep(0.05)\n")
        v._recorder = lambda: [sys.executable, "-c", script]
        model = FakeModel("open spotify")
        v._ears = WhisperEars(app.cfg, factory=lambda: model)
        v.listen_now(20)                                                          # no wake word needed right now (like the mic button)
        t = threading.Thread(target=v._loop, daemon=True)
        t.start()
        self.addCleanup(lambda: (v._stop.set(), v.shut_up()))
        t0 = time.time()
        while not heard and time.time() - t0 < 8:
            time.sleep(0.05)
        self.assertEqual(heard[:1], ["open spotify"])                            # not "an air drops"
        self.assertEqual(v.stats.get("whisper_fixed"), 1)
        self.assertTrue(model.calls)


class EarsLine(PMCase):
    def test_voice_page_says_which_ears(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        v = Voice(app.cfg, lambda *_: None)
        v._ears = WhisperEars(app.cfg, factory=lambda: FakeModel("x"))
        v._ears.device = "gpu"
        v.stats["whisper_fixed"] = 3
        self.assertEqual(GuiApi._ears_line(v), "Hearing: Whisper (accurate) on your graphics card - it has corrected 3 mishearings so far")
        app.cfg.set("voice.stt_engine", "vosk")
        self.assertEqual(GuiApi._ears_line(v), "Hearing: Vosk only (switched off)")
