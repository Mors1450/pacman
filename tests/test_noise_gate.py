"""Room noise must never become a request. Measured on the owner's PC (chat log 2027-01-01): dozens of '🎤 the', 'hm', a Whisper
loop 'what else can you do? ...' x10, a spoken 'working on it' for nothing, and typed work cancelled ('Okay, stopped.') by
noise heard while Pakman was talking. Unit tests with MOCK Whisper/fixer objects; the real microphone is Unproven on the
user's PC."""
import threading
import time
import unittest
from unittest import mock

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.interface import noisegate as G


class Gate(unittest.TestCase):
    def test_owner_log_noise_is_dropped(self):
        for noise in ("the", "The.", "hm", "she", "yo", "the the", "uh the", "fuck", "what?", "the awake", "jc seki",
                      "hm music"):
            self.assertFalse(G.verdict(noise, offline.intent)[0], noise)

    def test_real_requests_pass(self):
        for real in ("turn off the music", "pause", "stop", "yes", "no", "yeah", "open notepad", "what time is it",
                     "play me a song on spotify", "louder", "next"):
            self.assertTrue(G.verdict(real, offline.intent)[0], real)

    def test_whisper_no_speech_overrules_vosk_unless_it_is_a_crisp_command(self):
        self.assertFalse(G.verdict("the awake", offline.intent, "no_speech")[0])
        self.assertFalse(G.verdict("oh hello u fee camera", offline.intent, "hallucination")[0])
        self.assertTrue(G.verdict("pause the music", offline.intent, "no_speech")[0])     # Vosk heard a real command
        self.assertTrue(G.verdict("open the awake thing", offline.intent, "unsure")[0])   # unsure is not 'nobody spoke'

    def test_whisper_loop_is_collapsed(self):
        loop = ("what else can you do? what else can you do? what can you do? what can you do? what can you do? what? can you do? "
                "what? can you do? what? can you do? what? can you do? what? can you?")
        self.assertEqual(G.collapse_repeats(loop).lower().count("can you do"), 1)
        self.assertEqual(G.collapse_repeats("open open open open notepad"), "open notepad")
        self.assertEqual(G.collapse_repeats("no no wait"), "no no wait")                  # ordinary repetition stays
        self.assertEqual(G.collapse_repeats("play the next song"), "play the next song")


class FakeEars:
    def __init__(self, text, verdict):
        self.text, self.verdict, self.last_verdict = text, verdict, ""

    def hear(self, audio, hint=""):
        self.last_verdict = self.verdict
        return self.text


class VoiceDispatch(PMCase):
    def make(self, ears=None):
        from pacman_ai.config import Config
        from pacman_ai.interface.voice import Voice
        got, events = [], []
        v = Voice(Config(), got.append)
        v.bus = mock.Mock(publish=lambda kind, **kw: events.append((kind, kw)))
        v.ears = lambda: ears
        armed = []
        v._arm_ack = lambda *a: armed.append(a)
        return v, got, events, armed

    def _settle(self):
        time.sleep(0.3)

    def test_noise_shows_nothing_says_nothing_runs_nothing(self):
        v, got, events, armed = self.make()
        for noise in ("the", "hm", "she"):
            v._dispatch(noise, "owner", b"")
        self._settle()
        self.assertEqual(got, [])
        self.assertEqual(armed, [])
        self.assertFalse([e for e in events if e[0] == "voice_heard"])
        self.assertEqual(len([e for e in events if e[0] == "voice_ignored"]), 3)

    def test_whisper_says_nobody_spoke(self):
        v, got, events, armed = self.make(FakeEars("", "no_speech"))
        v._dispatch("the awake", "owner", b"\x01\x02" * 9000)
        self._settle()
        self.assertEqual((got, armed), ([], []))

    def test_a_real_request_is_shown_once_with_whisper_words(self):
        v, got, events, armed = self.make(FakeEars("Turn off the music.", "speech"))
        v._dispatch("turn off the music", "owner", b"\x01\x02" * 9000)
        self._settle()
        self.assertEqual(len(got), 1)
        self.assertIn("music", got[0].lower())
        heard = [e for e in events if e[0] == "voice_heard"]
        self.assertEqual(len(heard), 1)                           # not once for Vosk and again for Whisper
        self.assertEqual(len(armed), 1)

    def test_yes_to_did_you_say_passes(self):
        v, got, events, armed = self.make()
        v.fixer = mock.Mock(pending=("open notepad", time.time()), now=time.time,
                            pending_reply=lambda t: "open notepad")
        v._dispatch("uh", "owner", b"")                          # even a mumble goes to the 'did you say' handler
        self._settle()
        self.assertEqual(got, ["open notepad"])


class NoiseNeverCancelsTypedWork(PMCase):
    def test_cancel_voice_leaves_typed_requests_running(self):
        app = self.make_app()
        o = app.orchestrator
        g_all, g_voice = o._cancel_gen, o._voice_gen
        o.cancel_voice()
        self.assertEqual(o._cancel_gen, g_all)                     # typed work watches only cancel_all
        self.assertEqual(o._voice_gen, g_voice + 1)

    def test_a_typed_request_survives_speech_while_pakman_talks(self):
        app = self.make_app()
        started, release = threading.Event(), threading.Event()
        real = app.router.complete

        def slow(*a, **k):
            started.set()
            release.wait(5)
            return real(*a, **k)
        app.router.complete = slow
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("res", app.orchestrator.run("tell me a joke about cats", source="user")))
        t.start()
        self.assertTrue(started.wait(5))
        app.voice = mock.Mock(is_busy=lambda: True, speaker=lambda: "owner", turn_id=lambda: 1, wake_free_utterance=lambda: False,
                              _followup_from_window=False)
        app.cfg.set("voice.stream", False)
        app.cfg.set("voice.speak_replies", False)
        with mock.patch.object(app, "ask", lambda *a, **k: mock.Mock(answer="ok", ok=True)):
            app._on_voice_text("open the calculator")              # real speech while it talks: only SPOKEN work is dropped
        release.set()
        t.join(10)
        self.assertFalse(out["res"].answer.startswith("Okay, stopped."), out["res"].answer)


class EyesLookPastPakman(unittest.TestCase):
    def test_pakman_in_front_is_hidden_for_the_shot(self):
        from pacman_ai import app as A
        order = []
        out = A._eyes_capture(shoot=lambda: order.append("shot") or "s.png", front=lambda: 42, is_mine=lambda h: h == 42,
                              hide=lambda h: order.append(("hide", h)), show=lambda h: order.append(("show", h)), pause=0)
        self.assertEqual(out, "s.png")
        self.assertEqual(order, [("hide", 42), "shot", ("show", 42)])

    def test_pakman_comes_back_even_if_the_shot_fails(self):
        from pacman_ai import app as A
        order = []

        def boom():
            raise RuntimeError("no screen")
        with self.assertRaises(RuntimeError):
            A._eyes_capture(shoot=boom, front=lambda: 7, is_mine=lambda h: True, hide=lambda h: order.append("hide"),
                            show=lambda h: order.append("show"), pause=0)
        self.assertEqual(order, ["hide", "show"])

    def test_another_app_in_front_is_shot_as_is(self):
        from pacman_ai import app as A
        order = []
        A._eyes_capture(shoot=lambda: order.append("shot"), front=lambda: 5, is_mine=lambda h: False,
                        hide=lambda h: order.append("hide"), show=lambda h: order.append("show"), pause=0)
        self.assertEqual(order, ["shot"])


class CaptionTakenBack(PMCase):
    def test_ignored_after_display_removes_the_line(self):
        from pacman_ai.winapp.gui import GuiApi
        api = GuiApi.__new__(GuiApi)
        api.lock, api.transcript, api._next_id = threading.RLock(), [], 1
        api._save_chat = lambda: None
        api.add("you", api.VOICE_MARK + "geez")
        api.add("pacman", "hello")
        api._take_back_caption("geez")
        self.assertEqual([m["text"] for m in api.transcript], ["hello"])


if __name__ == "__main__":
    unittest.main()


class BrainSilenceSaysWhy(unittest.TestCase):
    def test_reasons(self):
        from pacman_ai.core.orchestrator import brain_silence
        self.assertIn("too big for this PC", brain_silence(["ollama: BackendError: connection failed: timed out"]))
        self.assertIn("isn't running", brain_silence(["ollama: BackendError: connection failed: [WinError 10061] refused"]))
        self.assertIn("usage limit", brain_silence(["openai: BackendError: HTTP 429: rate limit"]))
        self.assertIn("empty answer", brain_silence([]))


class WhatElseCanYouDo(unittest.TestCase):
    def test_routes_to_the_list(self):
        for q in ("what else can you do", "what else can you do?", "what more can you do"):
            self.assertEqual(offline.intent(q)["tool"], "abilities.list", q)
