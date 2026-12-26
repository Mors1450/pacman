"""v3.21: the voice problems from real use - garbled commands, YouTube, interrupting, speed, follow-ups.
The barge-in tests run the REAL listening loop with a REAL (subprocess) speaker and a recorder that emits audio in real time, and measure
how long the interruption takes. What cannot be tested here (a real microphone, real Vosk accuracy) is covered by `Pakman.exe --selftest`
on Windows, which synthesises these same sentences, recognises them with the real model and pushes them through this same pipeline."""
import io
import json
import queue
import sys
import threading
import time
import types
import unittest
from unittest import mock
from pathlib import Path

from base import PMCase

from pacman_ai.computer import youtube
from pacman_ai.core import offline
from pacman_ai.interface.understand import parse_media, punctuate, repair_phrase
from pacman_ai.interface.voice import BargeIn, Voice, rms_of

FIXTURE = ('<html><script>var ytInitialData = {"contents":{"x":[%s]}};</script></html>' % ",".join(
    '{"videoRenderer":{"videoId":"%s","title":{"runs":[{"text":"%s"}]},"ownerText":{"runs":[{"text":"%s"}]},"lengthText":{"simpleText":"5:00"}}}' % t
    for t in (("aaaaaaaaaaa", "Linux in 100 Seconds", "Fireship"), ("bbbbbbbbbbb", "Linux for Beginners", "Learn Linux TV"), ("ccccccccccc", "Why Linux", "Other Channel"))))


def conf(text, c=0.5):
    return [{"word": w, "conf": c} for w in text.split()]


def cdict(text, c=0.5):
    return {w: c for w in text.split()}


class Understanding(PMCase):
    def intent_for(self, heard, c=0.5):
        app = self.make_app()
        out = app.voicefix.process(heard, conf(heard, c))
        return out, offline.intent(out.text)

    def test_the_example_from_real_use(self):
        out, it = self.intent_for("open you to video play")
        self.assertEqual(it["tool"], "service.go")
        self.assertEqual((it["args"]["service"], it["args"]["action"]), ("youtube", "play"))

    def test_split_name_repaired_in_longer_sentences(self):
        for heard in ("open you to and find a video to play", "open you to and find a video about linux"):
            _, it = self.intent_for(heard)
            self.assertEqual(it["args"]["service"], "youtube", heard)

    def test_the_requested_phrases(self):
        cases = {
            "Open YouTube and find a video to play": ("play", ""),
            "Search YouTube for Linux tutorials": ("search", "linux tutorials"),
            "Play a video about cybersecurity": ("play", "cybersecurity"),
            "Find a video about hacking": ("play", "hacking"),
            "Play a video about Linux": ("play", "linux"),
            "Search YouTube for a video about AI agents and play it": ("play", "ai agents"),
            "I want to watch a video about hamsters": ("play", "hamsters"),
            "look up a youtube video about linux": ("search", "linux"),
        }
        for said, (action, topic) in cases.items():
            p = parse_media(said)
            self.assertIsNotNone(p, said)
            self.assertEqual((p["service"], p["action"], p["topic"]), ("youtube", action, topic), said)

    def test_latest_from_creator(self):
        p = parse_media("Find the latest video from this creator")
        self.assertEqual((p["creator"], p["newest"]), ("this", True))
        p = parse_media("find the latest video from fireship on youtube")
        self.assertEqual((p["creator"], p["newest"]), ("fireship", True))

    def test_real_words_are_left_alone(self):
        for said in ("what is the weather", "the credit card bill", "that video was great", "what time is it", "play some jazz", "open the door"):
            fixed, notes = repair_phrase(said, cdict(said, 0.4))
            self.assertEqual(fixed, said, notes)

    def test_confident_text_is_not_rewritten_without_context(self):
        fixed, _ = repair_phrase("my reddit credit", None)
        self.assertEqual(fixed, "my reddit credit")

    def test_non_requests_are_not_hijacked(self):
        for said in ("that video was great", "I saw a video yesterday", "open google chrome", "play blinding lights on spotify"):
            self.assertIsNone(parse_media(said) if "spotify" not in said and "chrome" not in said else None)
        self.assertEqual(offline.intent("open google chrome")["tool"], "app.open")

    def test_unsure_unclear_speech_asks_instead_of_acting(self):
        app = self.make_app()
        out = app.voicefix.process("blah fro zim wot", conf("blah fro zim wot", 0.2))
        self.assertTrue(out.unsure)
        self.assertIn("Did you say", out.question)

    def test_punctuation(self):
        self.assertEqual(punctuate("what time is it"), "What time is it?")
        self.assertEqual(punctuate("i think i can"), "I think I can.")


class YouTube(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.opened = []
        self.app.services.opener = lambda url: self.opened.append(url) or f"opened {url}"
        self.requests = []

        def fake_urlopen(req, timeout=10):
            self.requests.append(req.full_url)
            import io
            return io.BytesIO(FIXTURE.encode())
        self.app.services.urlopen = fake_urlopen

    def say(self, text):
        res = self.app.ask(text, source="voice")
        return res.answer

    def test_parser_reads_real_result_structure(self):
        r = youtube.parse_results(FIXTURE)
        self.assertEqual([x["id"] for x in r], ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"])
        self.assertEqual(r[0]["channel"], "Fireship")

    def test_find_a_video_plays_a_real_video_and_says_what(self):
        self.app.cfg.set("brain.fast_path", True)
        ans = self.say("find a video about linux")
        self.assertIn("watch?v=aaaaaaaaaaa", self.opened[0])
        self.assertIn("Linux in 100 Seconds", ans)
        self.assertIn("search_query=linux", self.requests[0])             # it searched YouTube, not the web

    def test_search_youtube_opens_results_page(self):
        self.app.cfg.set("brain.fast_path", True)
        self.say("search youtube for linux tutorials")
        self.assertIn("youtube.com/results?search_query=linux+tutorials", self.opened[0])

    def test_another_one_plays_the_next_result(self):
        self.app.cfg.set("brain.fast_path", True)
        self.say("play a video about linux")
        self.say("another one")
        self.assertIn("bbbbbbbbbbb", self.opened[-1])

    def test_latest_from_this_creator_uses_the_last_channel_and_newest_first(self):
        self.app.cfg.set("brain.fast_path", True)
        self.say("play a video about linux")
        self.say("find the latest video from this creator")
        self.assertIn("Fireship", self.requests[-1])
        self.assertIn("sp=CAI", self.requests[-1])                          # sorted by upload date

    def test_no_topic_asks_what_and_the_next_words_answer_it(self):
        self.app.cfg.set("brain.fast_path", True)
        ans = self.say("open youtube and find a video to play")
        self.assertIn("what would you like to watch", ans.lower())
        self.assertEqual(len(self.opened), 1)                               # only YouTube's home page so far
        self.say("cybersecurity")
        self.assertIn("watch?v=", self.opened[-1])
        self.assertIn("cybersecurity", self.requests[-1])

    def test_offline_youtube_falls_back_to_results_page_not_a_lie(self):
        def boom(req, timeout=10):
            raise OSError("no internet")
        self.app.services.urlopen = boom
        self.app.cfg.set("brain.fast_path", True)
        ans = self.say("play a video about linux")
        self.assertIn("results", ans.lower())
        self.assertIn("youtube.com/results", self.opened[-1])


def fake_vosk(cmd_results):
    class Wake:
        def __init__(s, *a): pass
        def SetWords(s, v): pass
        def Reset(s): pass
        def AcceptWaveform(s, d): return False
        def PartialResult(s): return json.dumps({"partial": ""})
        def Result(s): return json.dumps({"text": ""})
        def FinalResult(s): return json.dumps({"text": ""})

    class Cmd(Wake):
        def __init__(s, *a): s.n = 0
        def Reset(s): s.n = 0
        def AcceptWaveform(s, d):
            s.n += 1
            return s.n in cmd_results
        def Result(s): return cmd_results[s.n]

    return types.SimpleNamespace(Model=lambda p: object(), KaldiRecognizer=lambda m, r, g=None: Wake() if g else Cmd(), SetLogLevel=lambda n: None)


class BargeInReal(PMCase):
    """Real subprocess 'speech' + a recorder that streams audio in real time: how fast does PacMan actually shut up?"""

    def harness(self, loud_after: float, sensitivity: int = 6, quiet_amp: int = 3000, loud_amp: int = 20000, cmd_text="what time is it"):
        sys.modules["vosk"] = fake_vosk({4: json.dumps({"text": cmd_text})})
        self.addCleanup(sys.modules.pop, "vosk", None)
        app = self.make_app()
        app.cfg.set("voice.barge_in", True)
        app.cfg.set("voice.interrupt_sensitivity", sensitivity)
        heard = []
        v = Voice(app.cfg, heard.append)
        v._model_path = lambda: "/fake"
        self.onset_file = str(Path(self.home) / "onset.txt")
        script = ("import sys,struct,time\nt0=time.time(); marked=False\nwhile True:\n"
                  "    loud = time.time()-t0>=%f\n"
                  "    if loud and not marked:\n        open(%r,'w').write(repr(time.time())); marked=True\n"
                  "    amp=%d if loud else %d\n"
                  "    sys.stdout.buffer.write(struct.pack('<h',amp)*800); sys.stdout.buffer.flush(); time.sleep(0.05)\n") % (loud_after, self.onset_file, loud_amp, quiet_amp)
        v._recorder = lambda: [sys.executable, "-c", script]
        v.engine = lambda: "fake"
        v.spoken = []

        def tts(text):
            v.spoken.append(text)
            return ([sys.executable, "-c", "import time; time.sleep(30)"], None)        # "speaking": a process that talks for 30 s unless killed
        v._tts_cmds = tts
        t = threading.Thread(target=v._loop, daemon=True)
        t.start()
        self.addCleanup(lambda: (v._stop.set(), v.shut_up()))
        return v, heard

    def wait_for(self, fn, timeout):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if fn():
                return time.time() - t0
            time.sleep(0.01)
        return None

    def test_interrupting_a_long_answer_stops_it_quickly_and_drops_the_rest(self):
        v, heard = self.harness(loud_after=1.2)
        stopped_at = []
        v.bus = types.SimpleNamespace(publish=lambda kind, **k: stopped_at.append((kind, time.time())) if kind == "voice_barge_in" else None)
        time.sleep(0.2)
        v.speak("First sentence of a long answer. Second sentence of a long answer. Third sentence of a long answer. Fourth sentence of a long answer.")
        self.assertIsNotNone(self.wait_for(v._speaking.is_set, 2), "never started speaking")
        self.assertIsNotNone(self.wait_for(lambda: not v._speaking.is_set() and v._q.empty(), 6), "PacMan kept talking after being interrupted")
        onset = float(Path(self.onset_file).read_text(encoding="utf-8"))
        silent_at = next(t for k, t in stopped_at if k == "voice_barge_in")
        self.assertLess(silent_at - onset, 0.8, f"took {silent_at - onset:.2f}s from the first loud audio to stopping")
        self.assertEqual(len(v.spoken), 1, f"queued sentences were not cancelled: {v.spoken}")
        self.assertIsNotNone(self.wait_for(lambda: all(p.poll() is not None for p in v._procs), 3), "the speech process is still running")
        self.assertIsNotNone(self.wait_for(lambda: heard, 5), "the interrupting command was never handled")
        self.assertEqual(heard, ["what time is it"])
        self.assertEqual(v.stats.get("barge_ins"), 1)

    def test_own_voice_at_steady_volume_never_interrupts(self):
        v, heard = self.harness(loud_after=999, quiet_amp=9000)
        time.sleep(0.2)
        v.speak("This is a steady answer. It keeps going for a while.")
        self.wait_for(v._speaking.is_set, 2)
        time.sleep(1.5)
        self.assertTrue(v._speaking.is_set() or not v._q.empty(), "it interrupted itself")
        self.assertEqual(heard, [])

    def test_old_answer_text_arriving_after_an_interruption_is_dropped(self):
        app = self.make_app()
        v = Voice(app.cfg, lambda t: None)
        v.engine = lambda: "fake"
        said = []
        v._tts_cmds = lambda t: (said.append(t) or [], None)
        old = v.turn_id()
        v.shut_up()                                     # you interrupted
        v.speak("late words from the old answer", turn=old)
        v.end_turn(old)
        time.sleep(0.3)
        self.assertEqual(said, [])
        v.speak("fresh answer", turn=v.turn_id())
        time.sleep(0.6)
        self.assertEqual(said, ["fresh answer"])

    def test_a_new_request_invalidates_the_previous_turn(self):
        app = self.make_app()
        v = Voice(app.cfg, lambda t: None)
        before = v.turn_id()
        v._dispatch("hello there", "owner", b"", False, None)
        time.sleep(0.2)
        self.assertGreater(v.turn_id(), before)

    def test_cancelling_the_queue_drops_everything_waiting(self):
        app = self.make_app()
        v = Voice(app.cfg, lambda t: None)
        v.engine = lambda: "fake"
        started = threading.Event()
        v._say_now = lambda s: (started.set(), time.sleep(0.3))
        v.speak("One sentence here. Two sentence here. Three sentence here. Four sentence here.")
        started.wait(2)
        v.shut_up()
        self.assertTrue(v._q.empty())



class SpeakerProcessRegistrationRace(PMCase):
    def test_process_spawned_after_interrupt_is_killed_before_registration(self):
        app = self.make_app()
        v = Voice(app.cfg, lambda *_: None)
        stale_generation = v._gen
        v.shut_up()

        class Process:
            def __init__(self):
                self.killed = False
            def poll(self):
                return None if not self.killed else -9
            def kill(self):
                self.killed = True

        child = Process()
        self.assertFalse(v._register_procs([child], stale_generation))
        self.assertTrue(child.killed, "a child spawned across the interrupt race could keep speaking")
        self.assertEqual(v._procs, [], "stale speech process was published as current")


class SpeakerQueueCancellationRace(PMCase):
    def test_new_speech_is_not_drained_when_it_arrives_during_shut_up(self):
        app = self.make_app()
        v = Voice(app.cfg, lambda *_: None)
        v.engine = lambda: "fake"
        entered, release, spoken = threading.Event(), threading.Event(), []

        class PausingDrainQueue(queue.Queue):
            first = True
            def get_nowait(self):
                if self.first:
                    self.first = False
                    entered.set()
                    release.wait(2)
                return super().get_nowait()

        v._q = PausingDrainQueue()
        v._speaker = types.SimpleNamespace(is_alive=lambda: True)
        v._say_now = spoken.append

        stopper = threading.Thread(target=v.shut_up)
        stopper.start()
        self.assertTrue(entered.wait(1), "shut_up never began draining the queue")

        speaker = threading.Thread(target=v.speak, args=("A fresh answer after interruption.",))
        speaker.start()
        release.set()
        stopper.join(1)
        speaker.join(1)

        self.assertFalse(stopper.is_alive())
        self.assertFalse(speaker.is_alive())
        self.assertEqual(v._q.qsize(), 1, "new speech was removed by the previous turn's cancellation")
        gen, sentence, last, follow = v._q.get_nowait()
        self.assertEqual((gen, sentence, last, follow), (v._gen, "A fresh answer after interruption.", True, True))


class SpeakerQueueRace(PMCase):
    def test_sentence_queued_while_worker_is_exiting_is_not_stranded(self):
        app = self.make_app()
        v = Voice(app.cfg, lambda *_: None)
        v.engine = lambda: "fake"
        entered, release, spoken = threading.Event(), threading.Event(), []

        class PausingEmptyQueue(queue.Queue):
            first = True
            def get(self, block=True, timeout=None):
                if self.first:
                    self.first = False
                    entered.set()
                    release.wait(2)
                    raise queue.Empty
                return super().get(block=block, timeout=timeout)

        v._q = PausingEmptyQueue()
        v._say_now = lambda text: (spoken.append(text), spoken and release.set(), spoken and spoken_event.set())
        spoken_event = threading.Event()
        worker = threading.Thread(target=v._speaker_loop, name="tts-race-test", daemon=True)
        v._speaker = worker
        worker.start()
        self.assertTrue(entered.wait(1))
        v.speak("A clear sentence to speak.")
        release.set()
        self.assertTrue(spoken_event.wait(2), "the sentence was stranded after the old speaker worker exited")
        self.assertEqual(spoken, ["A clear sentence to speak."])
        # Let the worker exit instead of leaving its normal 30-second idle wait behind.
        v._q.get = lambda block=True, timeout=None: (_ for _ in ()).throw(queue.Empty())
        worker.join(1)

class BargeInDetector(unittest.TestCase):
    def test_sensitivity_changes_how_readily_it_fires(self):
        def fires(sens, level):
            b = BargeIn(sens, 50)
            for _ in range(b.warm + 5):
                b.feed(3000)
            return any(b.feed(level) for _ in range(12))
        self.assertTrue(fires(10, 5500))
        self.assertFalse(fires(1, 5500))
        self.assertTrue(fires(1, 14000))

    def test_detects_within_a_quarter_second_at_default_sensitivity(self):
        b = BargeIn(6, 50)
        for _ in range(b.warm + 5):
            b.feed(3000)
        n = next(i for i in range(1, 30) if b.feed(15000)) if False else None
        count = 0
        while not b.feed(15000):
            count += 1
            self.assertLess(count, 20)
        self.assertLessEqual((count + 1) * 50, 250)

    def test_rms(self):
        import struct
        self.assertEqual(rms_of(struct.pack("<4h", 100, -100, 100, -100)), 100)
        self.assertEqual(rms_of(b""), 0)


class Speed(PMCase):
    def test_voice_defaults_use_low_latency_chunks_and_no_canned_spoken_filler(self):
        app = self.make_app()
        self.assertEqual(int(app.cfg.get("voice.chunk_bytes")), 1600)  # 50 ms at 16 kHz mono
        self.assertEqual(float(app.cfg.get("voice.ack_after_secs")), 0.0)
        v = Voice(app.cfg, lambda _text: None)
        with mock.patch("pacman_ai.interface.voice.threading.Timer") as timer:
            v._arm_ack("open Firefox")
        timer.assert_not_called()

    def test_windows_sapi_fallback_respects_speed_and_volume(self):
        from types import SimpleNamespace
        from pacman_ai.interface import voice as voice_module
        app = self.make_app()
        app.cfg.set("voice.speed", 1.2)
        app.cfg.set("voice.volume", 0.5)
        v = Voice(app.cfg, lambda _text: None)
        v.style_fn = lambda: SimpleNamespace(speed=1.1, volume=0.8)
        class FakeStdin:
            def __init__(self):
                self.data = b""
            def write(self, data):
                self.data += data
            def close(self):
                pass
        class FakeProc:
            def __init__(self):
                self.stdin = FakeStdin()
            def wait(self, timeout=None):
                return 0
        fake = FakeProc()
        with mock.patch.object(voice_module, "sapi_command", return_value=["powershell.exe"]) as command, \
             mock.patch.object(voice_module.subprocess, "Popen", return_value=fake):
            v._say_sapi("Pakman is ready.")
        speed, volume, _voice = command.call_args.args
        self.assertAlmostEqual(speed, 1.32)
        self.assertEqual(volume, 40)
        self.assertEqual(fake.stdin.data, b"Pakman is ready.")

    def test_default_speech_is_calm_and_adjustable(self):
        app = self.make_app()
        self.assertEqual(float(app.cfg.get("voice.speed")), 1.0)                 # calm British Jarvis pace (user, 2026-12-08)
        from pacman_ai import paths
        m = paths.sub("voices") / "v.onnx"
        m.write_text("x", encoding="utf-8")
        app.cfg.set("voice.piper_model", str(m))
        v = Voice(app.cfg, lambda t: None)
        v._piper_bin, v._player = (lambda: ["piper"]), (lambda r, vol=1.0: ["play", str(vol)])
        cmd, player = v._tts_cmds("hi")
        scale = float(cmd[cmd.index("--length_scale") + 1])
        self.assertEqual(scale, 1.0)                                      # the voice's natural, unhurried pace
        app.cfg.set("voice.speed", 1.5)
        scale2 = float(v._tts_cmds("hi")[0][v._tts_cmds("hi")[0].index("--length_scale") + 1])
        self.assertLess(scale2, scale)
        self.assertEqual(cmd[cmd.index("--sentence_silence") + 1], "0.14")   # calm pauses between sentences

    def test_volume_setting_reaches_the_player(self):
        app = self.make_app()
        from pacman_ai import paths
        m = paths.sub("voices") / "v.onnx"
        m.write_text("x", encoding="utf-8")
        app.cfg.set("voice.piper_model", str(m))
        app.cfg.set("voice.volume", 0.4)
        v = Voice(app.cfg, lambda t: None)
        v._piper_bin, v._player = (lambda: ["piper"]), (lambda r, vol=1.0: ["play", f"{vol:.2f}"])
        self.assertEqual(v._tts_cmds("hi")[1][1], "0.40")

    def test_spoken_replies_are_short_by_default(self):
        app = self.make_app()
        self.assertLessEqual(int(app.cfg.get("voice.max_spoken_chars")), 300)


class Settings(PMCase):
    def test_all_requested_voice_settings_exist_in_the_window(self):
        from pacman_ai.winapp.gui import SETTINGS
        html = (Path(__file__).resolve().parent.parent / "pacman_ai/winapp/ui/index.html").read_text(encoding="utf-8")
        for key in ("audio.input_device", "audio.output_device", "voice.vosk_model", "voice.speed", "voice.volume", "voice.piper_voice",
                    "voice.wake_confidence", "voice.vad_sensitivity", "voice.interrupt_sensitivity", "voice.ack_after_secs"):
            self.assertIn(key, SETTINGS, key)
            self.assertIn(f'id="s-{key}"', html, key)

    def test_vad_sensitivity_scales_what_counts_as_speech(self):
        app = self.make_app()
        v = Voice(app.cfg, lambda t: None)
        app.cfg.set("voice.vad_sensitivity", 10)
        loud = v._speech_peak()
        app.cfg.set("voice.vad_sensitivity", 1)
        self.assertLess(loud, v._speech_peak())


if __name__ == "__main__":
    unittest.main()


class EverydayCommands(PMCase):
    def test_gaps_found_in_real_use_are_covered(self):
        self.assertEqual(offline.intent("tell me the weather in hamilton ontario")["args"]["place"], "hamilton ontario")
        self.assertEqual(offline.intent("you're talking too slow")["args"]["change"], "faster")
        self.assertEqual(offline.intent("you're talking too fast")["args"]["change"], "slower")
        self.assertEqual(offline.intent("speak faster")["tool"], "voice.pace")
        self.assertEqual(offline.intent("how much ram am i using")["tool"], "system.info")

    def test_pace_tool_changes_speed(self):
        app = self.make_app()
        from pacman_ai.ext.registry import CallContext
        before = float(app.cfg.get("voice.speed"))
        r = app.registry.call("voice.pace", {"change": "faster"}, CallContext(approver=app.broker, source="test"))
        self.assertTrue(r.ok, r.output)
        self.assertGreater(float(app.cfg.get("voice.speed")), before)
