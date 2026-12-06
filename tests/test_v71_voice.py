import os
import struct
import tempfile
import unittest
import wave

from base import PMCase
from pacman_ai.interface import voicetune as VT
from pacman_ai.security import voiceprint as vp
from test_v70_voiceprint import A, B, C, voice, np


def pcm_of(peaks):
    """Chunks (0.1 s) whose loudest sample is the given value."""
    out = b""
    for p in peaks:
        n = VT.CHUNK // 2
        out += struct.pack("<" + "h" * n, *([p] + [0] * (n - 1)))
    return out


class Tune(unittest.TestCase):
    def test_peaks_per_chunk(self):
        self.assertEqual(VT.chunk_peaks(pcm_of([10, 500, 3000])), [10, 500, 3000])

    def test_threshold_sits_between_room_and_voice(self):
        quiet = [200, 250, 300, 220, 260, 240, 280, 230, 210, 900] * 4        # one cough in the silence
        speech = [250, 6000, 7000, 5000, 250, 6500, 8000, 7500, 6000, 250] * 3
        r = VT.recommend(quiet, speech)
        self.assertGreater(r["speech_peak"], r["noise"] * 1.9)
        self.assertLess(r["speech_peak"], r["voice"] * 0.6 + 1)
        self.assertEqual(r["problems"], [])

    def test_noisy_room_and_quiet_voice_are_called_out(self):
        r = VT.recommend([1500] * 40, [1600, 2000, 1800, 2200] * 5)
        self.assertTrue(any("almost as loud" in p for p in r["problems"]))
        r = VT.recommend([100] * 40, [150, 900, 800, 1000] * 5)
        self.assertTrue(any("very quiet" in p for p in r["problems"]))

    def test_no_speech_gives_no_setting(self):
        r = VT.recommend([100] * 40, [90] * 80)
        self.assertIsNone(r["speech_peak"])
        self.assertTrue(r["problems"])

    def test_pause_sizing(self):
        sp = [0, 0, 5000, 5000, 0, 0, 0, 5000, 0]
        self.assertEqual(VT.pauses(sp, 1000), 0.3)
        self.assertEqual(VT.silence_secs_for(0.3), 0.8)
        self.assertEqual(VT.silence_secs_for(0.9), 1.4)
        self.assertEqual(VT.silence_secs_for(5), 2.0)
        self.assertEqual(VT.silence_secs_for(None, 1.2), 1.2)

    def test_whisper_hallucinations_are_dropped(self):
        for junk in ("", "Thank you.", " you ", "Thanks for watching!"):
            self.assertEqual(VT.clean_whisper(junk), "")
        self.assertEqual(VT.clean_whisper("  open   my notes "), "open my notes")

    def test_wav_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = VT.pcm_to_wav(b"\x01\x00" * 1600, os.path.join(d, "a.wav"))
            with wave.open(p) as w:
                self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (1, 16000, 1600))


class Seg:
    def __init__(self, t):
        self.text = t


class Eng:
    def __init__(self, name, ok=True, text="hello there", boom=False):
        self.name, self._ok, self.text, self.boom, self.paths = name, ok, text, boom, []

    def available(self):
        return self._ok, "" if self._ok else "not installed"

    def transcribe(self, path, progress=None):
        self.paths.append(path)
        assert os.path.exists(path)
        if self.boom:
            raise RuntimeError("x")
        return [Seg(self.text)]


class Tr:
    def __init__(self, engines):
        self._e = engines

    def engines(self):
        return self._e


class Whisper(unittest.TestCase):
    def test_uses_first_ready_whisper_engine_and_never_vosk(self):
        vosk, fw, cpp = Eng("vosk"), Eng("faster_whisper", text="Open my notes."), Eng("whisper_cpp")
        text, name = VT.transcribe_pcm(b"\x00\x01" * 1600, Tr([fw, cpp, vosk]))
        self.assertEqual((text, name), ("Open my notes.", "faster_whisper"))
        self.assertEqual(vosk.paths, [])
        self.assertFalse(os.path.exists(fw.paths[0]))                    # temp wav deleted

    def test_skips_missing_engines(self):
        text, name = VT.transcribe_pcm(b"\x00" * 3200, Tr([Eng("faster_whisper", ok=False), Eng("whisper_cpp", text="hi")]))
        self.assertEqual(name, "whisper_cpp")

    def test_nothing_installed_returns_empty(self):
        self.assertEqual(VT.transcribe_pcm(b"\x00" * 3200, Tr([Eng("faster_whisper", ok=False), Eng("vosk")])), ("", ""))

    def test_silence_hallucination_becomes_empty(self):
        self.assertEqual(VT.transcribe_pcm(b"\x00" * 3200, Tr([Eng("faster_whisper", text="Thank you.")]))[0], "")

    def test_temp_wav_removed_even_when_engine_crashes(self):
        e = Eng("faster_whisper", boom=True)
        with self.assertRaises(RuntimeError):
            VT.transcribe_pcm(b"\x00" * 3200, Tr([e]))
        self.assertFalse(os.path.exists(e.paths[0]))

    def test_config_defaults(self):
        app = PMCase.make_app if False else None
        from pacman_ai.config import DEFAULTS
        v = DEFAULTS["voice"]
        self.assertEqual((v["stt_engine"], v["speech_peak"], v["speaker_adapt"]), ("auto", 1500, False))   # auto: Whisper re-hears requests when installed (v4.2.x)


@unittest.skipIf(np is None, "numpy needed to make test voices")
class Adapt(PMCase):
    def enrolled(self):
        p = vp.VoicePrint(os.path.join(self.home, "vp.json"))
        p.enroll([voice(*A[:1], A, seed=i) if False else voice(120, A, seed=i) for i in range(6)])
        return p

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_confident_sentence_is_learned_but_limit_never_moves(self):
        p = self.enrolled()
        before = dict(p._load())
        thr, cen = before["threshold"], list(before["centroid"])
        learned = 0
        for i in range(10, 22):
            learned += p.adapt(voice(120, A, seed=i))
        d = p._load()
        self.assertGreater(learned, 0)
        self.assertEqual(d["threshold"], thr)
        self.assertEqual(d["var"], before["var"])
        self.assertLessEqual(len(d["adapted"]), vp.ADAPT_KEEP)
        self.assertEqual(len(d["samples"]), len(before["samples"]))
        self.assertEqual(oct(os.stat(p.path).st_mode & 0o777), "0o600")

    def test_other_voices_cannot_teach_it(self):
        p = self.enrolled()
        for i in range(15):
            self.assertFalse(p.adapt(voice(210, B, seed=100 + i)))
        self.assertFalse(p._load().get("adapted"))
        self.assertFalse(p.verify(voice(210, B, seed=999)).ok)

    def test_rolling_window_and_drift_guard(self):
        p = self.enrolled()
        for i in range(60):
            p.adapt(voice(120, A, seed=300 + i))
        d = p._load()
        self.assertLessEqual(len(d.get("adapted") or []), vp.ADAPT_KEEP)
        self.assertLessEqual(vp._dist(d["centroid"], d["base_centroid"], d["var"]), vp.ADAPT_MAX_DRIFT)

    def test_unenrolled_and_quiet_audio_do_nothing(self):
        self.assertFalse(vp.VoicePrint(os.path.join(self.home, "none.json")).adapt(voice(120, A)))
        self.assertFalse(self.enrolled().adapt(b"\x00\x00" * 8000))


if __name__ == "__main__":
    unittest.main()
