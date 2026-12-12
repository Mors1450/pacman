"""The user: 'the mic disconnects every time and doesn't stay on' and 'i can't hear it, it's something with pakman'.
Fakes are labelled: the audio library and the voice engine are replaced; the real Windows sound path is unproven here."""
import io
import json
import threading
import time
from unittest import mock

from base import PMCase


class FakeStream:
    def __init__(self, **k):
        self.written = []

    def start(self):
        pass

    def write(self, b):
        self.written.append(b)

    def stop(self):
        pass

    def close(self):
        pass


class FakeSD:
    """Mock of the sounddevice library: one speaker, one mic."""
    class default:
        hostapi = 0
        device = (0, 1)

    def __init__(self):
        self.streams = []

    def query_hostapis(self, i):
        return {"devices": [0, 1], "default_input_device": 0, "default_output_device": 1}

    def query_devices(self, dev=None, kind=None):
        devs = [{"name": "Mic (ME6S)", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 48000},
                {"name": "Speakers (Pebble V3)", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000}]
        if dev is None and kind is None:
            return devs
        return devs[1 if dev is None and kind == "output" else 0 if dev is None else dev]

    def RawInputStream(self, **k):
        s = FakeStream(**k)
        self.streams.append(s)
        return s

    def RawOutputStream(self, **k):
        s = FakeStream(**k)
        self.streams.append(s)
        return s



class MicrophoneFailover(PMCase):
    def test_missing_explicit_microphone_does_not_silently_switch_devices(self):
        from pacman_ai.winapp.audio import _open_input
        with self.assertRaisesRegex(RuntimeError, "choose another microphone or set input device to auto"):
            _open_input(FakeSD(), "Old Bluetooth Headset", 16000)

    def test_saved_microphone_is_still_preferred_when_available(self):
        from pacman_ai.winapp.audio import _open_input
        stream, index, name, _rate, _channels = _open_input(FakeSD(), "Mic (ME6S)", 16000)
        self.assertEqual(index, 0)
        self.assertEqual(name, "Mic (ME6S)")
        stream.close()

class SpeakerHelper(PMCase):
    def test_no_audio_from_the_voice_engine_is_reported_not_hidden(self):
        from pacman_ai.winapp import audio
        rep = self.tmp_file("play.json") if hasattr(self, "tmp_file") else __import__("tempfile").mktemp(suffix=".json")
        code = audio.play_main(["--rate", "22050", "--report-file", rep], sd=FakeSD(), inp=io.BytesIO(b""))
        self.assertEqual(code, 4)                                    # used to exit 0 = "worked", so nothing fell back
        self.assertEqual(json.load(open(rep))["bytes"], 0)

    def test_real_audio_is_played_and_reported(self):
        from pacman_ai.winapp import audio
        rep = __import__("tempfile").mktemp(suffix=".json")
        sd = FakeSD()
        code = audio.play_main(["--rate", "22050", "--report-file", rep], sd=sd, inp=io.BytesIO(audio.tone_bytes(secs=0.5)))
        self.assertEqual(code, 0)
        r = json.load(open(rep))
        self.assertGreater(r["bytes"], 20000)
        self.assertGreater(r["peak"], 5000)
        self.assertEqual(r["device"], "Speakers (Pebble V3)")
        self.assertTrue(sd.streams[0].written)

    def test_silent_piper_twice_switches_to_windows_voice(self):
        from pacman_ai.interface import voice as V
        app = self.make_app()
        v = V.Voice(app.cfg, lambda *_: None)
        with mock.patch.object(v, "piper_model", return_value="m.onnx"), \
             mock.patch.object(v, "_piper_bin", return_value=["piper"]), mock.patch.object(v, "_player", return_value=["play"]):
            self.assertEqual(v.engine(), "piper")
            v.piper_failures = 2
            self.assertEqual(v.engine(), "sapi")

    def test_say_now_falls_back_when_piper_or_player_cannot_start(self):
        from pacman_ai.interface import voice as V
        app = self.make_app()
        v = V.Voice(app.cfg, lambda *_: None)
        said = []
        with mock.patch.object(v, "_tts_cmds", return_value=(["missing-piper"], ["missing-player"])), \
             mock.patch.object(V.subprocess, "Popen", side_effect=FileNotFoundError("audio helper missing")), \
             mock.patch.object(v, "_say_sapi", side_effect=lambda text, _gen=None: said.append(text)):
            v._say_now("please do not go silent")
        self.assertEqual(said, ["please do not go silent"])
        self.assertEqual(v.piper_failures, 1)
        self.assertIn("switched to the Windows voice", v.last_error)

    def test_sapi_failure_is_reported_without_recursive_fallback(self):
        from pacman_ai.interface import voice as V
        app = self.make_app()
        v = V.Voice(app.cfg, lambda *_: None)
        with mock.patch.object(V.subprocess, "Popen", side_effect=FileNotFoundError("SAPI helper missing")):
            v._say_sapi("hello")
        self.assertIn("Windows speech fallback failed", v.last_error)

    def test_say_now_falls_back_when_piper_made_no_sound(self):
        from pacman_ai.interface import voice as V
        app = self.make_app()
        app.cfg.set("voice.echo_cancel", False)
        v = V.Voice(app.cfg, lambda *_: None)
        said = []

        class P:                                                     # fake processes: Piper prints nothing, the player exits 4
            def __init__(self, cmd, **k):
                self.cmd, self.stdin, self.stdout = cmd, io.BytesIO(), io.BytesIO()
                self.returncode = 4 if cmd == ["play"] else 0
            def wait(self, timeout=None):
                return self.returncode
            def poll(self):
                return self.returncode
            def kill(self):
                pass
        with mock.patch.object(v, "_tts_cmds", return_value=(["piper"], ["play"])), \
             mock.patch.object(V.subprocess, "Popen", P), mock.patch.object(v, "_say_sapi", side_effect=lambda text, _gen=None: said.append(text)), \
             mock.patch.object(v, "engine", return_value="piper"):
            v._say_now("hello there")
            v._say_now("hello again")
        self.assertEqual(said, ["hello there", "hello again"])        # you hear the Windows voice instead of nothing
        self.assertEqual(v.piper_failures, 2)
        self.assertIn("no sound", v.last_error)


class SelfTestRobustness(PMCase):
    def test_console_status_survives_legacy_windows_encoding(self):
        from pacman_ai.winapp import selftest

        class LegacyConsole:
            encoding = "cp1252"
            def __init__(self):
                self.text = ""
            def write(self, value):
                self.text += value.encode(self.encoding).decode(self.encoding)
            def flush(self):
                pass

        stream = LegacyConsole()
        with mock.patch.object(selftest.sys, "stdout", stream):
            selftest._console_print("Piper phoneme ɪ failed")
        self.assertIn(r"\u026a", stream.text)

    def test_piper_selftest_uses_the_same_cleaned_voice_config_as_live_speech(self):
        from pacman_ai.winapp import selftest
        from pacman_ai.interface import voice
        from pacman_ai.winapp import platform as P
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            voices = Path(td) / "voices"
            voices.mkdir()
            model = voices / "test.onnx"
            model.touch()
            out = Path(td) / "speech.wav"

            def synth(cmd, **kwargs):
                self.assertIn("--config", cmd)
                self.assertIn("cleaned-voice.json", cmd)
                out.write_bytes(b"x" * 3000)
                return mock.Mock(stderr=b"")

            with mock.patch.object(P, "bundled_piper", return_value="piper.exe"), \
                 mock.patch.object(P, "bundled", return_value=voices), \
                 mock.patch.object(voice, "piper_config", return_value="cleaned-voice.json"), \
                 mock.patch.object(selftest.subprocess, "run", side_effect=synth):
                ok, why = selftest._synth_piper("hello", out)
            self.assertTrue(ok, why)


class MicStaysOn(PMCase):
    def _voice(self):
        from pacman_ai.interface.voice import Voice
        app = self.make_app()
        app.cfg.set("voice.warm_up", False)
        v = Voice(app.cfg, lambda *_: None)
        v.check = lambda: (True, "")
        return v

    def test_restart_while_the_old_listener_is_still_closing(self):
        v = self._voice()
        runs = []

        def slow_loop():                                             # the old listener needs 0.6 s to notice it should stop
            runs.append(threading.current_thread())
            while not v._stop.is_set():
                time.sleep(0.02)
            time.sleep(0.6)
        v._loop = slow_loop
        v.start()
        time.sleep(0.1)
        v.stop(wait=0.05)                                            # gives up waiting before the old one has finished
        msg = v.start()                                              # this used to answer "voice already listening" and leave the mic dead
        self.assertNotIn("already listening", msg)
        time.sleep(0.3)
        self.assertTrue(v._thread.is_alive())
        self.assertFalse(v._stop.is_set())
        self.assertEqual(len(runs), 2)
        v.stop()
        self.assertFalse(v._thread.is_alive())

    def test_an_old_supervisor_never_runs_next_to_the_new_one(self):
        v = self._voice()
        alive = []

        def loop():
            alive.append(threading.current_thread())
            end = time.time() + 0.3
            while time.time() < end and not v._stop.is_set():
                time.sleep(0.02)                                     # the mic stream "ends" by itself: the supervisor restarts it
        v._loop = loop
        v.start()
        time.sleep(0.05)
        old = v._thread
        v._thread = threading.Thread(target=lambda: None)            # a newer start() took over
        time.sleep(0.5)
        self.assertEqual([t for t in alive if t is old], [old])      # the old supervisor did not start a second microphone stream
        v._stop.set()

    def test_mic_restart_is_logged_with_its_reason(self):
        app = self.make_app()
        app.bus.publish("voice_error", reason="the microphone stream ended", restarts=3)
        rows = app.audit.tail(5)
        self.assertTrue(any(r.get("event") == "mic_restarted" or r.get("kind") == "mic_restarted" or "mic_restarted" in json.dumps(r) for r in rows))


class CanYouHearMe(PMCase):
    def _hc(self, outputs, piper=True):
        from pacman_ai.winapp.hearcheck import HearCheck
        app = self.make_app()
        said = []
        hc = HearCheck(app, say=said.append, outputs_fn=lambda: outputs, piper_fn=lambda: piper)
        return app, hc, said

    OUTS = [{"name": "Microsoft Sound Mapper - Output", "virtual": False}, {"name": "Speakers (Pebble V3)", "virtual": False},
            {"name": "Realtek Digital Output (Realtek", "virtual": False}, {"name": "Speakers (2- ME6S)", "virtual": False},
            {"name": "CABLE Input (VB-Audio)", "virtual": True}]

    def test_no_tries_windows_voice_then_each_speaker_and_yes_keeps_it(self):
        app, hc, said = self._hc(self.OUTS)
        st = hc.answer("start")
        self.assertTrue(st["active"])
        self.assertEqual(st["of"], 5)                          # default, Windows voice, Pebble, Realtek, ME6S (not the mapper or a virtual cable)
        self.assertEqual(len(said), 1)
        hc.answer("no")
        self.assertTrue(app.cfg.get("voice.force_windows_voice"))
        hc.answer("no")
        self.assertFalse(app.cfg.get("voice.force_windows_voice"))
        self.assertEqual(app.cfg.get("audio.output_device"), "Speakers (Pebble V3)")
        st = hc.answer("yes")
        self.assertFalse(st["active"])
        self.assertIn("Pebble V3", st["message"])
        self.assertTrue(app.cfg.get("voice.hear_confirmed"))
        self.assertEqual(app.cfg.get("audio.output_device"), "Speakers (Pebble V3)")   # kept

    def test_nothing_heard_ends_with_windows_voice_and_the_volume_mixer_tip(self):
        app, hc, said = self._hc(self.OUTS[:2])
        hc.answer("start")
        for _ in range(5):
            st = hc.answer("no")
        self.assertFalse(st["active"])
        self.assertIn("Volume Mixer", st["message"])
        self.assertTrue(app.cfg.get("voice.force_windows_voice"))
        self.assertFalse(app.cfg.get("voice.hear_confirmed"))

    def test_cancel_puts_settings_back(self):
        app, hc, _ = self._hc(self.OUTS)
        app.cfg.set("audio.output_device", "Speakers (2- ME6S)")
        hc.answer("start"); hc.answer("no"); hc.answer("no")
        hc.answer("cancel")
        self.assertEqual(app.cfg.get("audio.output_device"), "Speakers (2- ME6S)")
        self.assertFalse(app.cfg.get("voice.force_windows_voice"))
        self.assertIsNone(hc.state())

    def test_without_piper_only_the_windows_voice_is_tried(self):
        _app, hc, _ = self._hc(self.OUTS, piper=False)
        self.assertEqual(hc.answer("start")["of"], 1)

    def test_saying_i_cant_hear_you_starts_it(self):
        from pacman_ai.core import offline
        for p in ("I cannot hear you there is like something wrong with the program that I cannot hear you", "i cant hear anything", "can't hear you"):
            self.assertEqual(offline.intent(p)["tool"], "voice.doctor", p)
        self.assertNotEqual((offline.intent("i cant hear the music") or {}).get("tool"), "voice.doctor")
        app, hc, said = self._hc(self.OUTS)
        app.hearcheck = hc
        from pacman_ai.ext.registry import CallContext
        from base import AlwaysYes
        r = app.registry.call("voice.doctor", {}, CallContext(approver=AlwaysYes()))
        self.assertIn("press Yes", r.output)
        self.assertTrue(hc.state()["active"])


class VolumeMixer(PMCase):
    def test_parse(self):
        from pacman_ai.winapp.control_win import parse_app_volume
        r = parse_app_volume("Pakman\t0.00\tTrue\nFIXED\tPakman\npowershell\t1.00\tFalse\n")
        self.assertEqual(r["sessions"], [("Pakman", 0.0, True), ("powershell", 1.0, False)])
        self.assertEqual(r["fixed"], ["Pakman"])
        self.assertEqual(parse_app_volume("ERR no default speaker")["error"], "no default speaker")

    @__import__("unittest").skipUnless(__import__("os").name == "nt", "real Windows audio COM")
    def test_real_mixer_code_compiles_and_runs(self):
        from pacman_ai.winapp.control_win import app_volume
        r = app_volume(apply=False)
        # the CI machine may have no speaker at all: then the code must say so, not crash in PowerShell
        self.assertTrue(r["error"] in ("", "no default speaker") or "speaker" in r["error"].lower() or "0x80070490" in r["error"], r)
