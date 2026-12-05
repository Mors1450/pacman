import json
import os
import time
import unittest

from base import PMCase
from pacman_ai.interface import voice_setup
from pacman_ai.interface.voice import BargeIn, Voice, normalize_wake_text, wake_confident


class Barge(unittest.TestCase):
    def test_own_voice_does_not_trigger(self):
        b = BargeIn(6, 100, need_ms=400, warm_ms=300)
        self.assertFalse(any(b.feed(p) for p in [6000, 6200, 5900, 6100, 6300, 5800, 6000, 6100, 6000, 5900]))   # steady echo of itself

    def test_talking_over_triggers_after_sustained_loudness(self):
        b = BargeIn(6, 100, need_ms=400, warm_ms=300)
        for p in (3000, 3100, 2900):                       # learn baseline (its own voice)
            self.assertFalse(b.feed(p))
        fired = [b.feed(p) for p in (9000, 9500, 9200, 9400)]
        self.assertEqual(fired, [False, False, False, True])

    def test_single_spike_ignored_and_quiet_room_floor(self):
        b = BargeIn(6, 100, need_ms=400, warm_ms=300)
        for p in (100, 120, 90):
            b.feed(p)
        self.assertFalse(any(b.feed(p) for p in (200, 1500, 2000, 100, 150, 2400)))      # below the absolute floor: noise
        self.assertFalse(any(b.feed(p) for p in (20000, 100, 100, 20000, 100)))           # lone spikes decay away

    def test_reset_clears_state(self):
        b = BargeIn(6, 100, need_ms=400, warm_ms=300)
        for p in (1000, 1000, 1000, 9000, 9000, 9000):
            b.feed(p)
        b.reset()
        self.assertEqual((b._seen, b._hits), (0, 0))


class Wake(PMCase):
    def test_misheard_variants_normalise(self):
        for t in ("Pack man", "pac-man", "pac men", "PAC MAN", "pec mon"):
            self.assertEqual(normalize_wake_text(t), "pac man")
        self.assertEqual(normalize_wake_text("package manager"), "package manager")       # not over-eager

    def test_is_wake_and_strip_handle_variants(self):
        v = Voice(self.make_app().cfg, lambda t: None)
        self.assertTrue(v.is_wake("hey pack man"))
        self.assertEqual(v.strip_wake("pack man open firefox"), "open firefox")
        self.assertFalse(v.is_wake("what's in the package manager"))

    def test_confidence_gate(self):
        good = json.dumps({"text": "pac man", "result": [{"word": "pac", "conf": 0.95}, {"word": "man", "conf": 0.9}]})
        weak = json.dumps({"text": "pac man", "result": [{"word": "pac", "conf": 0.3}, {"word": "man", "conf": 0.4}]})
        self.assertTrue(wake_confident(good, 0.5))
        self.assertFalse(wake_confident(weak, 0.5))
        self.assertTrue(wake_confident('{"text": "pac man"}', 0.5))                     # no confidences available: allow
        self.assertTrue(wake_confident("garbage", 0.5))


class Conversation(PMCase):
    def voice(self):
        v = Voice(self.make_app().cfg, lambda t: None)
        v.spoken = []
        v.engine = lambda: "espeak-ng"
        v._q.put = lambda item: v.spoken.append(item[1])            # capture instead of speaking
        v._speaker = type("T", (), {"is_alive": lambda self: True})()
        return v

    def test_question_extends_followup_window(self):
        v = Voice(self.make_app().cfg, lambda t: None)
        self.assertEqual(v.followup_secs("Done, sir."), 8)
        self.assertGreaterEqual(v.followup_secs("Which file did you mean?"), 20)
        v.cfg.set("voice.follow_up_secs", 0)
        self.assertEqual(v.followup_secs("Really?"), 0)

    def test_lets_talk_enters_conversation_mode(self):
        v = self.voice()
        self.assertEqual(v.route("let's talk"), "meta")
        self.assertTrue(v.hot_active())
        self.assertIn("10 minutes", v.spoken[-1])
        self.assertEqual(v.route("go to sleep"), "meta")
        self.assertFalse(v.hot_active())

    def test_ack_spoken_only_when_slow(self):
        v = self.voice()
        v.cfg.set("voice.ack_after_secs", 0.15)
        v._arm_ack()
        time.sleep(0.4)
        self.assertEqual(v.spoken, ["One moment."])
        v.spoken.clear()
        v._arm_ack()
        v.speak("Done, sir.")                                         # real answer arrives first: ack cancelled
        time.sleep(0.4)
        self.assertEqual([s for s in v.spoken if s in Voice.ACKS], [])
        v.cfg.set("voice.ack_after_secs", 0)
        v._arm_ack()
        self.assertIsNone(v._ack_timer)

    def test_ack_does_not_overwrite_last_spoken_or_open_followup(self):
        v = self.voice()
        v.speak("Which one?")
        v.speak("One moment.", follow=False, _ack=True)
        self.assertEqual(v._last_spoken, "Which one?")

    def test_shut_up_cancels_pending_ack(self):
        v = self.voice()
        v.cfg.set("voice.ack_after_secs", 0.2)
        v._arm_ack()
        v.shut_up()
        time.sleep(0.4)
        self.assertEqual(v.spoken, [])


class Voices(PMCase):
    def test_choose_installed_voice_by_name(self):
        app = self.make_app()
        from pacman_ai import paths
        d = paths.sub("voices")
        for n in ("en_GB-alan-medium", "en_US-lessac-medium"):
            (d / f"{n}.onnx").write_text("x", encoding="utf-8")
        v = Voice(app.cfg, lambda t: None)
        self.assertEqual(v.installed_voices(), ["en_GB-alan-medium", "en_US-lessac-medium"])
        self.assertTrue(v.piper_model().endswith("alan-medium.onnx"))
        app.cfg.set("voice.piper_voice", "en_US-lessac-medium")
        self.assertTrue(v.piper_model().endswith("lessac-medium.onnx"))
        app.cfg.set("voice.piper_voice", "does-not-exist")
        self.assertTrue(v.piper_model().endswith("alan-medium.onnx"))                  # falls back sensibly

    def test_speed_is_clamped(self):
        app = self.make_app()
        from pacman_ai import paths
        m = paths.sub("voices") / "v.onnx"
        m.write_text("x", encoding="utf-8")
        app.cfg.set("voice.piper_model", str(m))
        v = Voice(app.cfg, lambda t: None)
        v._piper_bin, v._player = (lambda: ["piper"]), (lambda r, vol=1.0: ["aplay"])
        app.cfg.set("voice.speed", 99)
        self.assertIn("0.50", v._tts_cmds("x")[0])
        app.cfg.set("voice.speed", 0.1)
        self.assertIn("2.00", v._tts_cmds("x")[0])


class Setup(unittest.TestCase):
    def test_voice_urls_only_for_catalog_names(self):
        urls = voice_setup.voice_urls("alan")
        self.assertEqual(urls[0][1], "en_GB-alan-medium.onnx")
        self.assertTrue(all(u.startswith("https://huggingface.co/rhasspy/piper-voices/") for u, _ in urls))
        for bad in ("../../etc/passwd", "alan/../x", "", "evil.com"):
            with self.assertRaises(ValueError):
                voice_setup.voice_urls(bad)


if __name__ == "__main__":
    unittest.main()


class LoopSmoke(PMCase):
    """Runs the real listening loop against a fake `vosk` module and a fake recorder, to catch logic errors without a microphone."""

    def run_loop(self, chunks, wake_results, cmd_results, barge=False, speaking_during=()):
        import sys
        import threading
        import types
        calls = {"cmd_resets": 0, "wake_resets": 0}

        class WakeRec:
            def __init__(s, *a): s.n = 0
            def SetWords(s, v): pass
            def Reset(s): calls["wake_resets"] += 1
            def AcceptWaveform(s, d):
                s.n += 1
                return s.n in wake_results
            def Result(s): return wake_results[s.n]

        class CmdRec:
            def __init__(s, *a): s.n = 0
            def Reset(s): calls["cmd_resets"] += 1; s.n = 0
            def AcceptWaveform(s, d):
                s.n += 1
                return s.n in cmd_results
            def Result(s): return cmd_results[s.n]
            def FinalResult(s): return json.dumps({"text": ""})

        made = []
        def KaldiRecognizer(model, rate, grammar=None):
            r = WakeRec() if grammar else CmdRec()
            made.append(r)
            return r
        fake = types.SimpleNamespace(Model=lambda p: object(), KaldiRecognizer=KaldiRecognizer, SetLogLevel=lambda n: None)
        sys.modules["vosk"] = fake
        self.addCleanup(sys.modules.pop, "vosk", None)
        app = self.make_app()
        app.cfg.set("voice.barge_in", barge)
        heard = []
        v = Voice(app.cfg, heard.append)
        v._model_path = lambda: "/fake"
        script = "import sys,struct\nfor amp in %r:\n    sys.stdout.buffer.write(struct.pack('<h', amp) * 1600)\n" % (chunks,)
        v._recorder = lambda: [sys.executable, "-c", script]
        v.engine = lambda: "none"
        t = threading.Thread(target=v._loop, daemon=True)
        if speaking_during:
            v._speaking.set()
        t.start()
        t.join(10)
        return v, heard, calls, made

    def test_wake_then_command_is_dispatched_with_one_recognizer(self):
        wake = {2: json.dumps({"text": "pack man", "result": [{"word": "pac", "conf": 0.9}, {"word": "man", "conf": 0.9}]})}
        cmd = {2: json.dumps({"text": "open firefox"})}
        v, heard, calls, made = self.run_loop([100] * 8, wake, cmd)
        time.sleep(0.2)
        self.assertEqual(heard, ["open firefox"])
        self.assertEqual(sum(isinstance(m, type(made[1])) for m in made), 1)         # only ONE command recognizer ever built
        self.assertGreaterEqual(calls["cmd_resets"], 1)

    def test_low_confidence_wake_word_is_ignored(self):
        wake = {2: json.dumps({"text": "pac man", "result": [{"word": "pac", "conf": 0.1}, {"word": "man", "conf": 0.2}]})}
        v, heard, calls, made = self.run_loop([100] * 8, wake, {2: json.dumps({"text": "open firefox"})})
        time.sleep(0.2)
        self.assertEqual(heard, [])

    def test_barge_in_stops_speech_and_listens(self):
        cmd = {3: json.dumps({"text": "stop that please"})}
        chunks = [3000, 3000, 3000, 20000, 20000, 20000, 20000, 20000, 20000, 20000]
        import threading
        v = None
        # PacMan is "speaking" for the whole run; loud chunks must interrupt it
        v, heard, calls, made = self.run_loop(chunks, {}, cmd, barge=True, speaking_during=True)
        time.sleep(0.2)
        self.assertFalse(v._speaking.is_set())
        self.assertEqual(heard, ["stop that please"])

    def test_no_barge_in_when_disabled(self):
        chunks = [3000] * 3 + [20000] * 7
        v, heard, calls, made = self.run_loop(chunks, {}, {3: json.dumps({"text": "hello"})}, barge=False, speaking_during=True)
        time.sleep(0.2)
        self.assertEqual(heard, [])
        self.assertTrue(v._speaking.is_set())
