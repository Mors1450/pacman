"""Blueprint 64: hold the hotkey to talk. While it's held, everything said is one request (pauses don't end it); letting go
takes it at once. A quick tap still just summons Pakman. Fake recogniser + a real recorder subprocess for the voice loop
(MOCK speech recognition); the real Windows hotkey and key-hold are exercised with injected key presses on Windows."""
import json
import os
import sys
import threading
import time
import unittest

from base import PMCase
from test_v82_voice_pipeline import fake_vosk

from pacman_ai.winapp.hotkey import HoldWatch


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Watch(unittest.TestCase):
    def run_watch(self, down_until, max_hold=60.0):
        c, ev = Clock(), []
        w = HoldWatch(lambda: c.t < down_until, lambda: ev.append(("hold", round(c.t, 2))),
                      lambda: ev.append(("release", round(c.t, 2))), hold_after=0.35, poll=0.05, max_hold=max_hold,
                      clock=c, sleep=c.sleep)
        return w.run(), ev

    def test_tap_is_not_a_hold(self):
        self.assertEqual(self.run_watch(0.2), ("tap", []))

    def test_hold_then_release(self):
        kind, ev = self.run_watch(2.0)
        self.assertEqual(kind, "hold")
        self.assertEqual([e[0] for e in ev], ["hold", "release"])
        self.assertAlmostEqual(ev[0][1], 0.35, delta=0.06)
        self.assertAlmostEqual(ev[1][1], 2.0, delta=0.06)

    def test_a_lost_key_up_still_ends_the_hold(self):
        kind, ev = self.run_watch(10_000, max_hold=5)
        self.assertEqual([e[0] for e in ev], ["hold", "release"])
        self.assertLessEqual(ev[1][1], 5.06)

    def test_release_is_called_even_if_the_hold_callback_breaks(self):
        c, ev = Clock(), []

        def boom():
            raise RuntimeError("voice side broke")
        w = HoldWatch(lambda: c.t < 1, boom, lambda: ev.append("release"), clock=c, sleep=c.sleep)
        with self.assertRaises(RuntimeError):
            w.run()
        self.assertEqual(ev, ["release"])              # the voice side is never left thinking the key is still held


class VoiceLoop(PMCase):
    def harness(self, results):
        sys.modules["vosk"] = fake_vosk(results)
        self.addCleanup(sys.modules.pop, "vosk", None)
        from pacman_ai.interface.voice import Voice
        app = self.make_app()
        app.cfg.set("voice.barge_in", False)
        heard = []
        v = Voice(app.cfg, heard.append)
        v._model_path = lambda: "/fake"
        script = ("import sys,struct,time\nwhile True:\n    sys.stdout.buffer.write(struct.pack('<h',2000)*800);"
                  " sys.stdout.buffer.flush(); time.sleep(0.05)\n")
        v._recorder = lambda: [sys.executable, "-c", script]
        v.engine = lambda: "fake"
        v._tts_cmds = lambda t: ([sys.executable, "-c", "import time; time.sleep(30)"], None)
        t = threading.Thread(target=v._loop, daemon=True)
        t.start()
        self.addCleanup(lambda: (v._stop.set(), v.shut_up()))
        end = time.time() + 5
        while not v.listening and time.time() < end:
            time.sleep(0.02)
        return v, heard

    def test_pauses_while_held_do_not_end_the_request(self):
        v, heard = self.harness({3: json.dumps({"text": "open notepad"}), 7: json.dumps({"text": "and type hello"})})
        v.hold_start()
        time.sleep(1.2)                                   # ~24 chunks: both "pauses" (results at chunks 3 and 7) have passed
        self.assertEqual(heard, [], "a pause while the key was held ended the request")
        v.hold_end()
        end = time.time() + 3
        while not heard and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(heard, ["open notepad and type hello"])

    def test_letting_go_takes_it_at_once(self):
        v, heard = self.harness({2: json.dumps({"text": "what time is it"})})
        v.hold_start()
        time.sleep(0.5)
        t0 = time.time()
        v.hold_end()
        while not heard and time.time() - t0 < 3:
            time.sleep(0.01)
        self.assertEqual(heard, ["what time is it"])
        self.assertLess(time.time() - t0, 0.6)            # no waiting for a pause after the key comes up

    def test_holding_stops_pakman_talking(self):
        v, heard = self.harness({})
        v.speak("A long answer that goes on. And on for a while longer.")
        end = time.time() + 2
        while not v._speaking.is_set() and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(v._speaking.is_set())
        v.hold_start()
        self.assertFalse(v._speaking.is_set())
        v.hold_end()


@unittest.skipUnless(os.name == "nt", "real Windows hotkey and injected key presses")
class RealHotkeyHold(unittest.TestCase):
    """RegisterHotKey + GetAsyncKeyState with keys injected by keybd_event: a real tap and a real hold."""

    def setUp(self):
        from pacman_ai.winapp.hotkey import Hotkey
        self.ev = []
        self.hk = Hotkey("ctrl+alt+shift+f9", lambda: self.ev.append("press"),
                         on_hold=lambda: self.ev.append("hold"), on_release=lambda: self.ev.append("release"))
        if not self.hk.start():
            self.skipTest(f"hotkey not available: {self.hk.error}")
        self.addCleanup(self.hk.stop)

    def keys(self, down: bool):
        import ctypes
        u = ctypes.windll.user32
        for vk in ((0x11, 0x12, 0x10, 0x78) if down else (0x78, 0x10, 0x12, 0x11)):   # ctrl alt shift F9
            u.keybd_event(vk, 0, 0 if down else 0x2, 0)

    def wait(self, n, secs=3):
        end = time.time() + secs
        while len(self.ev) < n and time.time() < end:
            time.sleep(0.02)

    def test_tap_and_hold(self):
        self.keys(True)
        time.sleep(0.08)
        self.keys(False)
        self.wait(1)
        time.sleep(0.6)
        self.assertEqual(self.ev, ["press"])
        self.assertEqual(self.hk.last, "tap")
        self.ev.clear()
        self.keys(True)
        t0 = time.time()
        self.wait(2)
        held_after = time.time() - t0
        time.sleep(0.5)
        self.assertEqual(self.ev, ["press", "hold"])        # still held: not released yet
        self.keys(False)
        self.wait(3)
        self.assertEqual(self.ev, ["press", "hold", "release"])
        self.assertEqual(self.hk.last, "hold")
        print(f"\nREAL HOLD-TO-TALK KEY: tap seen as a tap; hold seen after {held_after:.2f} s, release seen")


class LauncherWiring(PMCase):
    def test_switch_is_read_each_time(self):
        from pacman_ai.winapp.launcher import Runtime as Launcher
        app = self.make_app()
        calls = []
        app.voice = type("V", (), {"listening": True, "_held": False,
                                   "hold_start": lambda s: (calls.append("start"), setattr(s, "_held", True)),
                                   "hold_end": lambda s: (calls.append("end"), setattr(s, "_held", False))})()
        la = Launcher.__new__(Launcher)
        la.app = app
        app.cfg.set("voice.hold_to_talk", False)
        la._hold_down()
        la._hold_up()
        self.assertEqual(calls, [])                         # off: a hold does nothing beyond the normal summon
        app.cfg.set("voice.hold_to_talk", True)
        la._hold_down()
        la._hold_up()
        self.assertEqual(calls, ["start", "end"])
