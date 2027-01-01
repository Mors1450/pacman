import json
import os
import struct
import threading
import time
import unittest
from pathlib import Path

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.security import voiceprint as vp

try:
    import numpy as np
except ImportError:                          # the accuracy tests need numpy only to MAKE test voices quickly; the code itself doesn't
    np = None

A = [(700, 150), (1200, 200), (2500, 250)]
B = [(400, 120), (2200, 250), (3100, 300)]
C = [(650, 160), (1300, 200), (2400, 260)]


def voice(f0, formants, secs=2.6, seed=0, noise=0.01, gain=0.5):
    """A synthetic 'person': a buzzing source at pitch f0 shaped by formant peaks, syllable rhythm, wobble and room noise."""
    rnd = np.random.default_rng(seed)
    n = int(secs * 16000)
    t = np.arange(n) / 16000
    base = f0 * (1 + rnd.uniform(-0.03, 0.03))
    f = base * (1 + 0.05 * np.sin(2 * np.pi * 0.7 * t + seed))
    phase = 2 * np.pi * np.cumsum(f) / 16000
    sig = np.zeros(n)
    for h in range(1, int(4000 / base) + 1):
        a = sum(np.exp(-(((h * base) - fm) / bw) ** 2) for fm, bw in formants) / h
        sig += a * np.sin(h * phase + rnd.uniform(0, 6.28))
    env = (0.5 + 0.5 * np.sin(2 * np.pi * 3.2 * t + seed)) ** 1.5
    sig = sig * env * gain * 0.18 + rnd.normal(0, noise, n)
    return (np.clip(sig, -1, 1) * 32767).astype("<i2").tobytes()


def tone(secs=2.0, amp=8000, freq=200):
    n = int(secs * 16000)
    import math
    return struct.pack("<" + "h" * n, *[int(amp * math.sin(2 * math.pi * freq * i / 16000)) for i in range(n)])


class Signal(unittest.TestCase):
    def test_too_little_audio_is_not_judged(self):
        self.assertIsNone(vp.features(b""))
        self.assertIsNone(vp.features(b"\x00\x00" * 100))
        self.assertIsNone(vp.features(b"\x00\x00" * 16000 * 3))                  # three seconds of silence
        self.assertIsNone(vp.features(tone(0.5)))                                # half a second

    def test_fft_matches_numpy_if_present(self):
        if np is None:
            self.skipTest("no numpy")
        x = [float((i * 7) % 13) - 6 for i in range(vp.FRAME)]
        mine = vp._fft_mag(x)
        ref = np.abs(np.fft.rfft(np.array(x), vp.NFFT))
        self.assertLess(max(abs(a - b) for a, b in zip(mine, ref)), 1e-6)

    def test_pure_python_path_gives_the_same_numbers(self):
        pcm = tone(1.6)
        fast, slow = vp.features(pcm, use_numpy=True), vp.features(pcm, use_numpy=False)
        self.assertIsNotNone(fast)
        for a, b in zip(fast, slow):
            if a is not None:
                self.assertAlmostEqual(a, b, places=5)

    def test_pitch_is_found(self):
        import math
        frame = [math.sin(2 * math.pi * 150 * i / 16000) + 0.4 * math.sin(2 * math.pi * 300 * i / 16000) for i in range(640)]
        self.assertAlmostEqual(vp._pitch(frame), 150, delta=6)
        self.assertIsNone(vp._pitch([0.0] * 640))


@unittest.skipIf(np is None, "numpy needed to synthesise test voices quickly")
class Accuracy(PMCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass() if hasattr(super(), "setUpClass") else None
        cls.enroll_audio = [voice(110, A, seed=s, noise=0.008 + 0.002 * (s - 10), gain=0.4 + 0.05 * (s - 10)) for s in range(10, 16)]

    def vpr(self):
        p = vp.VoicePrint(Path(self.home) / "vp.json")
        p.enroll(self.enroll_audio)
        return p

    def test_enrolled_voice_scores_better_than_other_voices(self):
        p = self.vpr()
        mine = [p.verify(voice(110, A, seed=s, noise=0.01, gain=0.45)).ratio for s in (50, 51, 52, 53, 54)]
        other = [p.verify(voice(f0, fm, seed=60 + i)).ratio for i, (f0, fm) in enumerate([(210, B), (140, B), (190, B), (95, B)])]
        similar = [p.verify(voice(f0, C, seed=70 + i)).ratio for i, f0 in enumerate((125, 150, 165))]
        mine.sort()
        self.assertLess(mine[len(mine) // 2], 1.0, mine)                           # most of YOUR samples pass
        self.assertTrue(all(r > 2.0 for r in other), other)                        # clearly different voices are far outside the limit
        self.assertGreater(min(similar), mine[len(mine) // 2], (similar, mine))     # similar voices score worse than you do
        self.assertTrue(all(not p.verify(voice(f0, fm, seed=80 + i)).ok for i, (f0, fm) in enumerate([(210, B), (140, B)])))

    def test_strictness_moves_the_bar(self):
        p = self.vpr()
        pcm = voice(110, A, seed=52, noise=0.012, gain=0.5)
        loose, normal, strict = p.verify(pcm, 0.5), p.verify(pcm, 1.0), p.verify(pcm, 3.0)
        self.assertLess(loose.ratio, normal.ratio)
        self.assertLess(normal.ratio, strict.ratio)
        self.assertAlmostEqual(strict.threshold * 3, normal.threshold, places=6)

    def test_too_short_to_verify_is_none(self):
        self.assertIsNone(self.vpr().verify(voice(110, A, secs=0.7, seed=5)))

    def test_not_enrolled_means_no_verdict(self):
        self.assertIsNone(vp.VoicePrint(Path(self.home) / "none.json").verify(voice(110, A, seed=1)))

    def test_enrollment_needs_enough_clear_speech(self):
        p = vp.VoicePrint(Path(self.home) / "e.json")
        with self.assertRaisesRegex(ValueError, "at least 5"):
            p.enroll(self.enroll_audio[:3])
        with self.assertRaisesRegex(ValueError, "too quiet or short"):
            p.enroll([b"\x00\x00" * 1000] * 6)
        self.assertFalse(p.enrolled())

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_storage_is_private_numbers_only_and_deletable(self):
        p = self.vpr()
        path = Path(self.home) / "vp.json"
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertLess(path.stat().st_size, 20000)                               # a few hundred numbers, not audio
        self.assertEqual(len(data["samples"]), 6)
        self.assertTrue(vp.VoicePrint(path).enrolled())                           # survives a restart
        self.assertEqual(p.info()["samples"], 6)
        self.assertTrue(p.clear())
        self.assertFalse(path.exists())
        self.assertFalse(p.enrolled())
        self.assertFalse(p.clear())

    def test_corrupt_file_is_just_not_enrolled(self):
        path = Path(self.home) / "bad.json"
        path.write_text("{not json", encoding="utf-8")
        self.assertFalse(vp.VoicePrint(path).enrolled())


class Stub:
    """A voiceprint that returns a canned verdict, to test the decision rules on their own."""
    def __init__(self, ok=None, enrolled=True):
        self.ok, self._en = ok, enrolled

    def enrolled(self):
        return self._en

    def verify(self, pcm, strictness=1.0):
        return None if self.ok is None else vp.Verdict(self.ok, 0.5 if self.ok else 3.0, 1.0, 2.0)


class Decisions(unittest.TestCase):
    def who(self, ok, mode, text="open my notes", guest=False, enrolled=True, vpobj="stub"):
        obj = Stub(ok, enrolled) if vpobj == "stub" else vpobj
        return vp.classify(obj, mode, 1.0, b"", text, guest)[0]

    def test_off_and_unenrolled_change_nothing(self):
        self.assertEqual(self.who(False, "off"), "owner")
        self.assertEqual(self.who(False, ""), "owner")
        self.assertEqual(self.who(False, "strict", enrolled=False), "owner")
        self.assertEqual(self.who(False, "strict", vpobj=None), "owner")

    def test_owner_always_passes(self):
        for mode in ("soft", "strict"):
            self.assertEqual(self.who(True, mode), "owner")

    def test_other_voices(self):
        self.assertEqual(self.who(False, "soft"), "guest")
        self.assertEqual(self.who(False, "strict"), "ignore")
        self.assertEqual(self.who(False, "strict", guest=True), "guest")        # guest mode lets them in as guests
        self.assertEqual(self.who(False, "STRICT"), "ignore")

    def test_unjudgeable_audio_is_never_the_owner(self):
        self.assertEqual(self.who(None, "soft"), "guest")
        self.assertEqual(self.who(None, "strict"), "guest")                      # not ignored (can't tell), but limited

    def test_anyone_can_say_stop(self):
        for phrase in ("stop", "Stop it.", "emergency stop", "pac man stop", "be quiet", "cancel that", "stop talking"):
            self.assertEqual(self.who(False, "strict", text=phrase), "guest", phrase)
        self.assertEqual(self.who(False, "strict", text="stop the recording and delete my files"), "ignore")

    def test_why_is_explained(self):
        self.assertIn("does not match", vp.classify(Stub(False), "strict", 1.0, b"", "x")[1])
        self.assertIn("too little speech", vp.classify(Stub(None), "soft", 1.0, b"", "x")[1])


class Capture(unittest.TestCase):
    def test_waits_for_speech_then_stops_at_silence(self):
        quiet = struct.pack("<" + "h" * 1600, *[50] * 1600)
        loud = struct.pack("<" + "h" * 1600, *[9000] * 1600)
        chunks = iter([quiet, quiet, loud, loud, quiet, quiet, quiet, quiet, quiet, loud])
        t = [0.0]

        def read():
            t[0] += 0.3
            return next(chunks, b"")
        out = vp.capture_pcm(read, max_secs=20, silence_secs=0.9, now=lambda: t[0])
        self.assertEqual(len(out), 1600 * 2 * 5)                                 # 2 loud + 3 quiet chunks until the silence limit; leading quiet skipped
        t[0] = 0.0
        self.assertEqual(vp.capture_pcm(lambda: b"", now=lambda: t[0]), b"")

    def test_gives_up_at_max_secs(self):
        loud = struct.pack("<" + "h" * 1600, *[9000] * 1600)
        t = [0.0]

        def read():
            t[0] += 1.0
            return loud
        out = vp.capture_pcm(read, max_secs=5, silence_secs=0.9, now=lambda: t[0])
        self.assertLessEqual(len(out), 1600 * 2 * 6)


class FakeVoice:
    def __init__(self, who="guest"):
        self.who, self.said, self.quiet = who, [], 0

    def speaker(self):
        return self.who

    def speak(self, text, follow=True):
        self.said.append(text)

    def shut_up(self):
        self.quiet += 1


class Guests(PMCase):
    def join(self):
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.name.startswith("Thread") and t.daemon:
                t.join(3)

    def test_registry_refuses_everything_off_the_guest_list(self):
        from pacman_ai.ext.registry import CallContext
        app = self.make_app()
        for tool, args in (("memory.search", {"query": "password"}), ("fs.read", {"path": "/etc/hostname"}), ("terminal.run", {"command": "id"}),
                           ("lecture.ask", {"question": "x"}), ("mail.unread", {}), ("system.info", {})):
            r = app.registry.call(tool, args, CallContext(source="voice_guest"))
            self.assertFalse(r.ok, tool)
            self.assertIn("your own voice", r.output, tool)
        self.assertTrue(app.registry.call("system.time", {}, CallContext(source="voice_guest")).ok)
        for t in vp.GUEST_TOOLS:                                                 # the allow-list is all low-risk by construction
            tool = app.registry.get(t)
            if tool is not None:
                lvl = tool.risk({}) if callable(tool.risk) else tool.risk
                self.assertLessEqual(lvl[0] if isinstance(lvl, tuple) else lvl, 1, t)

    def test_guest_text_never_touches_the_brain_memory_or_dashboard(self):
        app = self.make_app()
        brain = self.script(app, ["SHOULD NEVER BE ASKED"])
        app.voice = FakeVoice("guest")
        sunk = []
        app.voice_sink = sunk.append
        app._on_voice_text("what's in my notes about my bank account")
        for t in list(threading.enumerate()):
            if t.daemon and t is not threading.current_thread():
                t.join(3)
        self.assertEqual(brain.seen, [])
        self.assertEqual(sunk, [])
        self.assertEqual(len(app.voice.said), 1)
        self.assertIn("only take a few simple requests", app.voice.said[0])

    def test_guest_can_ask_the_time_and_stop(self):
        app = self.make_app()
        app.voice = FakeVoice("guest")
        app._guest_text("what time is it")
        self.assertRegex(app.voice.said[-1], r"\d")
        app._guest_text("stop")
        self.assertEqual(app.voice.quiet, 1)
        app._guest_text("be quiet")
        self.assertEqual(app.voice.quiet, 2)
        app._guest_text("emergency stop")
        self.assertTrue(app.guardian.estopped)

    def test_owner_still_goes_through_the_normal_path(self):
        app = self.make_app()
        app.voice = FakeVoice("owner")
        sunk = []
        app.voice_sink = sunk.append
        app._on_voice_text("hello there")
        self.assertEqual(sunk, ["hello there"])


class VoiceObject(PMCase):
    def make(self, **cfg):
        from pacman_ai.config import Config
        from pacman_ai.interface.voice import Voice
        c = Config()
        for k, v in cfg.items():
            c.set(k.replace("__", "."), v)
        seen = []
        v = Voice(c, lambda text: seen.append((text, v.speaker())))
        return v, seen

    def test_speaker_travels_with_the_request_thread(self):
        v, seen = self.make()
        v._arm_ack = lambda *a: None
        self.assertEqual(v.speaker(), "owner")
        v._dispatch("what time is it", "guest")                   # real requests: a lone made-up word is now room noise
        v._dispatch("open notepad", "owner")
        time.sleep(0.3)
        self.assertEqual(sorted(seen), [("open notepad", "owner"), ("what time is it", "guest")])
        self.assertEqual(v.speaker(), "owner")                                   # the listening thread itself is unaffected

    def test_guest_mode_times_out_and_can_be_ended(self):
        v, _ = self.make()
        self.assertFalse(v.guest_mode_on())
        self.assertIn("30 minutes", v.set_guest(30))
        self.assertTrue(v.guest_mode_on())
        self.assertIn("off", v.set_guest(0))
        self.assertFalse(v.guest_mode_on())
        v._guest_until = time.time() - 1
        self.assertFalse(v.guest_mode_on())

    def test_mode_setting(self):
        v, _ = self.make(voice__speaker_mode="STRICT")
        self.assertEqual(v.speaker_mode(), "strict")
        v2, _ = self.make(voice__speaker_mode="banana")
        self.assertEqual(v2.speaker_mode(), "off")
        self.assertEqual(v2.identify(b"", "hi")[0], "owner")

    def test_loop_obeys_the_decision(self):
        """The audio loop can't run without a microphone, so check its source for the three rules that matter."""
        src = Path(__file__).resolve().parent.parent.joinpath("pacman_ai/interface/voice.py").read_text(encoding="utf-8")
        loop = src[src.index("def _loop"):src.index("\n    _followup_from_window = False")]
        self.assertIn('who == "ignore"', loop)
        self.assertLess(loop.index("self.identify("), loop.index("self.route(text)"))   # the speaker is checked BEFORE listening-mode commands run
        self.assertIn("self._dispatch(text, who,", loop)
        self.assertEqual(loop.count("cmd_buf.clear()"), 7)       # +1: the "stop" word while PacMan is talking; +1: hold-to-talk start


class Wiring(PMCase):
    def test_phrases_and_tools(self):
        I = offline.intent
        self.assertEqual(I("guest mode on")["args"]["minutes"], 30)
        self.assertEqual(I("turn off guest mode")["args"]["minutes"], 0)
        self.assertEqual(I("guest mode for 2 hours")["args"]["minutes"], 120)
        self.assertEqual(I("who can you listen to")["tool"], "voice.speaker_status")
        app = self.make_app()
        self.assertIsNotNone(app.registry.get("voice.guest"))
        self.assertIn("not enrolled", app.registry.call("voice.speaker_status", {}).output)
        self.assertIn("nobody to let in", app.registry.call("voice.guest", {"minutes": 10}).output)
        from pacman_ai.interface.voice import Voice
        app.voice = Voice(app.cfg, lambda t: None)
        self.assertIn("Guest mode on for 10 minutes", app.registry.call("voice.guest", {"minutes": 10}).output)
        self.assertIn("Guest mode: ON", app.registry.call("voice.speaker_status", {}).output)

    def test_guest_cannot_turn_guest_mode_on(self):
        from pacman_ai.ext.registry import CallContext
        app = self.make_app()
        self.assertFalse(app.registry.call("voice.guest", {"minutes": 99}, CallContext(source="voice_guest")).ok)

    def test_cli_clear(self):
        from pacman_ai import cli
        self.assertEqual(cli.main(["voice-enroll", "--clear"]), 0)


if __name__ == "__main__":
    unittest.main()
