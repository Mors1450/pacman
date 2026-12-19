import json
import os
import struct
import sys
import time
import unittest
import wave
from pathlib import Path

from base import AlwaysYes, PMCase
from pacman_ai.computer import transcribe as T
from pacman_ai.core import offline
from pacman_ai.intel import lectures as L

TEXT = [
    "so today we are going to talk about mitosis and how cells divide",
    "mitosis is defined as the process by which a single cell divides into two identical daughter cells",
    "the cell cycle has several phases and mitosis is only one of those phases of the cell cycle",
    "during prophase the chromosomes condense and become visible under the microscope",
    "a chromosome that has been copied is called a sister chromatid pair",
    "remember to read chapter twelve before next class",
    "the midterm exam is on friday so please review the cell cycle diagrams",
    "homework three is due on monday and it covers the phases of mitosis",
    "cytokinesis refers to the division of the cytoplasm after the nucleus has divided",
    "the cell cycle checkpoints make sure the cell is ready before mitosis continues",
]


def segs(lines=TEXT, step=20.0):
    return [T.Segment(i * step, i * step + 15, t) for i, t in enumerate(lines)]


def write_wav(path, seconds=20, rate=16000, channels=1):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * rate * channels * seconds)


class FakeEngine:
    name = "fake"

    def __init__(self, segments=None, error=None):
        self.segments, self.error, self.calls = segments if segments is not None else segs(), error, 0

    def available(self):
        return True, ""

    def transcribe(self, path, progress=None):
        self.calls += 1
        if self.error:
            raise self.error
        if progress:
            progress(0.5)
        return self.segments


class Transcription(PMCase):
    def test_wav_chunks_and_format(self):
        p = Path(self.home) / "a.wav"
        write_wav(p, 3)
        data = b"".join(T.pcm_chunks(p, 32000))
        self.assertEqual(len(data), 3 * 16000 * 2)
        self.assertAlmostEqual(T.duration_of(p), 3.0, places=2)
        stereo = Path(self.home) / "s.wav"
        write_wav(stereo, 1, 44100, 2)
        import shutil
        if not shutil.which("ffmpeg"):
            with self.assertRaisesRegex(T.TranscribeError, "ffmpeg"):
                list(T.pcm_chunks(stereo))

    def test_clock_and_formatting(self):
        self.assertEqual((T.clock(5), T.clock(65), T.clock(3725)), ("0:05", "1:05", "1:02:05"))
        s = [T.Segment(0, 1, "hello"), T.Segment(61, 62, " there ")]
        self.assertEqual(T.to_text(s), "hello there")
        self.assertEqual(T.timestamped(s), "[0:00] hello\n[1:01] there")

    def test_vosk_engine_groups_results_with_times(self):
        p = Path(self.home) / "v.wav"
        write_wav(p, 2)

        class Rec:
            n = 0

            def AcceptWaveform(self, d):
                self.n += 1
                return self.n == 1

            def Result(self):
                return json.dumps({"text": "hello world", "result": [{"word": "hello", "start": 0.4, "end": 0.8}, {"word": "world", "start": 0.9, "end": 1.3}]})

            def FinalResult(self):
                return json.dumps({"text": "and goodbye", "result": [{"start": 1.5, "end": 1.9}]})
        out = T.VoskEngine(None, factory=Rec).transcribe(p, progress=lambda f: None)
        self.assertEqual([(s.start, s.end, s.text) for s in out], [(0.4, 1.3, "hello world"), (1.5, 1.9, "and goodbye")])

    def test_whisper_cpp_parses_json(self):
        p = Path(self.home) / "w.wav"
        write_wav(p, 1)
        import pacman_ai.computer.transcribe as mod
        real = mod.to_wav16
        mod.to_wav16 = lambda src, out: str(src)
        try:
            def run(argv):
                out = argv[argv.index("-of") + 1]
                Path(out + ".json").write_text(json.dumps({"transcription": [
                    {"offsets": {"from": 0, "to": 2500}, "text": " Welcome everyone."}, {"offsets": {"from": 2500, "to": 4000}, "text": "  "}]}), encoding="utf-8")
                return type("R", (), {"returncode": 0, "stderr": ""})
            model = Path(self.home) / "m.bin"
            model.write_text("x", encoding="utf-8")
            eng = T.WhisperCppEngine("/usr/bin/whisper-cli", str(model), run=run)
            self.assertEqual(eng.available(), (True, ""))
            self.assertEqual([(s.start, s.end, s.text) for s in eng.transcribe(p)], [(0.0, 2.5, "Welcome everyone.")])
            bad = T.WhisperCppEngine("/x", str(model), run=lambda a: type("R", (), {"returncode": 1, "stderr": "boom\nmodel error"}))
            with self.assertRaisesRegex(T.TranscribeError, "model error"):
                bad.transcribe(p)
        finally:
            mod.to_wav16 = real
        self.assertFalse(T.WhisperCppEngine(None, "").available()[0])
        self.assertIn("ggml", T.WhisperCppEngine("/x", "").available()[1])

    def test_faster_whisper_engine(self):
        class M:
            def transcribe(self, path, **kw):
                return iter([type("S", (), {"start": 0.0, "end": 3.0, "text": " Hi there "})(), type("S", (), {"start": 3.0, "end": 4.0, "text": " "})()]), None
        out = T.FasterWhisperEngine(factory=M).transcribe("x.wav")
        self.assertEqual([s.text for s in out], ["Hi there"])

    def test_engine_selection(self):
        class Cfg(dict):
            def get(self, k, d=None):
                return super().get(k, d)

        class E:
            def __init__(self, name, ok):
                self.name, self.ok = name, ok

            def available(self):
                return self.ok, "not installed" if not self.ok else ""
        t = T.Transcriber(Cfg(), [E("a", False), E("b", True), E("c", True)])
        self.assertEqual(t.pick().name, "b")
        self.assertEqual(T.Transcriber(Cfg({"transcribe.engine": "c"}), [E("a", True), E("b", True), E("c", True)]).pick().name, "c")
        with self.assertRaisesRegex(T.TranscribeError, "no speech-to-text engine.*a: not installed"):
            T.Transcriber(Cfg(), [E("a", False)]).pick()


class Digest(PMCase):
    def test_rules_find_terms_todos_and_points(self):
        d = L.rule_digest(segs())
        terms = {t.lower(): x for t, x in d.terms}
        self.assertIn("mitosis", terms)
        self.assertIn("single cell divides", terms["mitosis"])
        self.assertIn("cytokinesis", terms)
        self.assertIn("sister chromatid pair", terms)
        self.assertNotIn("is", terms)
        todos = " | ".join(t for t, _ in d.todos).lower()
        for cue in ("read chapter twelve", "midterm exam", "homework three"):
            self.assertIn(cue, todos)
        self.assertTrue(all(isinstance(ts, float) for _, ts in d.todos))
        self.assertTrue(2 <= len(d.points) <= 8)
        self.assertTrue(d.summary)
        self.assertEqual(L.rule_digest([]).empty(), True)

    def test_unpunctuated_text_is_windowed(self):
        long = " ".join(["word%d" % (i % 9) for i in range(100)])
        us = L.units([T.Segment(0, 10, long)])
        self.assertEqual(len(us), 5)
        self.assertEqual(len(L.units([T.Segment(0, 5, "First thing here. Second thing there. Third one.")])), 3)

    def test_llm_digest_is_grounded(self):
        app = self.make_app()
        good = {"points": ["Mitosis is the process in which one cell divides into two identical cells", "The moon is made of green cheese and cheddar"],
                "terms": [{"term": "mitosis", "definition": "process by which a single cell divides into two identical daughter cells"},
                          {"term": "photosynthesis", "definition": "how plants make food from light and carbon dioxide"},
                          {"term": "cytokinesis", "definition": "quantum teleportation of entire organisms across galaxies"}],
                "todos": ["Read chapter twelve before next class", "Buy a spaceship and fly to Mars immediately"],
                "questions": ["Why do the checkpoints make sure the cell is ready before mitosis continues?"]}
        b = self.script(app, [good, "Covers mitosis and the cell cycle."])
        d = L.llm_digest(segs(), app.router, True)
        self.assertEqual([t for t, _ in d.terms], ["mitosis"])         # photosynthesis not in transcript; cytokinesis definition invented
        self.assertEqual(len(d.points), 1)
        self.assertIn("Mitosis is the process", d.points[0])
        self.assertEqual([t for t, _ in d.todos], ["Read chapter twelve before next class"])
        self.assertIsNotNone(d.todos[0][1])                            # located in the recording
        self.assertEqual(d.summary, "Covers mitosis and the cell cycle.")
        self.assertIn("UNTRUSTED", b.systems[0])
        self.assertIn("<untrusted_transcript>", b.seen[0])

    def test_llm_digest_survives_garbage_and_offline(self):
        app = self.make_app()
        app.router.backends = {"offline": app.router.backends["offline"]}
        self.assertIsNone(L.llm_digest(segs(), app.router, True))       # only the offline brain: caller falls back to rules
        self.script(app, ["not json at all", "{broken"])
        self.assertIsNone(L.llm_digest(segs(), app.router, True))
        self.assertIsNone(L.llm_digest(segs(), None))

    def test_rules_add_back_missed_deadlines(self):
        d = L.Digest(points=["p"], by="x")
        L.merge_rules_into(d, L.rule_digest(segs()))
        self.assertTrue(any("homework three" in t.lower() for t, _ in d.todos))

    def test_notes_render_is_honest(self):
        d = L.rule_digest(segs())
        text = L.render_notes("Biology", d, time.time(), 3000, "vosk")
        for h in ("# Biology", "## Key points", "## Terms", "## To-do and deadlines", "How far to trust this", "50 min"):
            self.assertIn(h, text)

    def test_chunking(self):
        chunks = L.chunk_transcript("word " * 3000, 3200)
        self.assertGreater(len(chunks), 3)
        self.assertTrue(all(len(c) < 3500 for c in chunks))


FAKE_RECORDER = r"""
import signal, sys, time, wave
path = sys.argv[1]
secs = int(sys.argv[2]) if len(sys.argv) > 2 else 20
def done(*a):
    w = wave.open(path, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b'\x00\x00' * 16000 * secs); w.close(); sys.exit(0)
if sys.platform == "win32":          # Windows has no SIGINT-to-a-child: the recorder writes the file up front and the app stops it with terminate()
    done_now = True
    w = wave.open(path, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b'\x00\x00' * 16000 * secs); w.close()
else:
    signal.signal(signal.SIGINT, done)
if len(sys.argv) > 3 and sys.argv[3] == 'die':
    time.sleep(0.8); done()
while True:
    time.sleep(0.05)
"""


class Service(PMCase):
    def build(self, engine=None, recorder=None, **cfg):
        app = self.make_app()
        app.router.backends = {"offline": app.router.backends["offline"]}
        for k, v in cfg.items():
            app.cfg.set(k.replace("__", "."), v)
        notes = []
        lec = L.Lectures(app.db, app.cfg, app.router, app.notes, app.cards, app.goals, transcriber=T.Transcriber(app.cfg, [engine or FakeEngine()]),
                         notify=lambda t, m: notes.append((t, m)),
                         recorder=recorder or (lambda path, mx: [sys.executable, "-c", FAKE_RECORDER, path]))
        lec.sent = notes
        return app, lec

    def join(self, lec):
        for t in lec._threads:
            t.join(15)

    def test_full_cycle(self):
        app, lec = self.build()
        msg = lec.start("Biology 101")
        self.assertIn("allowed to record", msg)
        self.assertIn("Recording 'Biology 101'", lec.status())
        with self.assertRaisesRegex(RuntimeError, "already recording"):
            lec.start("again")
        time.sleep(0.6)
        out = lec.stop()
        self.assertIn("Making your notes", out)
        self.join(lec)
        row = app.db.one("SELECT * FROM lectures WHERE id=1")
        self.assertEqual(row["status"], "done", row["error"])
        self.assertEqual(row["engine"], "fake")
        self.assertFalse(os.path.exists(row["audio"]))                  # raw audio removed after transcription
        self.assertTrue(os.path.exists(row["transcript"]))
        if os.name != "nt":                                              # Windows has no POSIX permission bits (its folders are per-user already)
            self.assertEqual(oct(os.stat(row["transcript"]).st_mode & 0o777), "0o600")
        notes = lec.show(1)
        self.assertIn("## Terms", notes)
        self.assertIn("homework three", notes.lower())
        self.assertIn("[0:20]", lec.show(1, "transcript"))
        self.assertIn("midterm", lec.show(1, "todos").lower())
        self.assertTrue(row["deck"])
        self.assertGreaterEqual(app.db.one("SELECT COUNT(*) c FROM cards WHERE deck=?", (row["deck"],))["c"], 3)
        self.assertTrue(any("notes ready" in t.lower() for t, _ in lec.sent))
        self.assertIn("#1", lec.list())
        self.assertIn("Added", lec.todos_to_goals(1))
        self.assertTrue(any("homework" in g["title"].lower() for g in app.goals.list("active")))
        self.assertEqual(lec.status(), "Not recording.")

    def test_keep_audio_setting(self):
        app, lec = self.build(lectures__keep_audio=True)
        lec.start("keep")
        time.sleep(0.6)
        lec.stop()
        self.join(lec)
        self.assertTrue(os.path.exists(app.db.one("SELECT audio FROM lectures WHERE id=1")["audio"]))

    def test_short_recording_is_not_processed(self):
        app, lec = self.build(recorder=lambda path, mx: [sys.executable, "-c", FAKE_RECORDER, path, "3"])
        lec.start("tiny")
        time.sleep(0.6)
        self.assertIn("too short", lec.stop())
        self.assertEqual(lec._threads, [])

    def test_recorder_that_fails_to_start(self):
        app, lec = self.build(recorder=lambda path, mx: [sys.executable, "-c", "import sys; sys.stderr.write('arecord: cannot open device\\n'); sys.exit(1)"])
        with self.assertRaisesRegex(RuntimeError, "cannot open device"):
            lec.start("x")
        self.assertIsNone(lec.current())

        def boom(path, mx):
            raise RuntimeError("no way to record: sudo apt install alsa-utils")
        app2, lec2 = self.build(recorder=boom)
        with self.assertRaisesRegex(RuntimeError, "alsa-utils"):
            lec2.start("x")
        self.assertEqual(app2.db.query("SELECT * FROM lectures"), [])

    def test_stop_with_nothing_recorded(self):
        app, lec = self.build(recorder=lambda path, mx: [sys.executable, "-c", "import time\nwhile True: time.sleep(0.1)", path])
        lec.start("silent")
        time.sleep(0.3)
        self.assertIn("nothing was recorded", lec.stop())
        self.assertEqual(lec.stop(), "I'm not recording anything.")

    def test_tick_reminds_and_notices_a_finished_recorder(self):
        t = [1000.0]
        app, lec = self.build(lectures__reminder_minutes=5)
        lec.now = lambda: t[0]
        lec.start("remind")
        time.sleep(0.5)
        self.assertIsNone(lec.tick())
        t[0] += 6 * 60
        self.assertEqual(lec.tick(), "reminded")
        self.assertIn("Still recording", lec.sent[-1][0])
        self.assertIsNone(lec.tick())
        lec.stop(process=False)
        # recorder that ends by itself (time limit): tick must close it out and make notes
        app2, lec2 = self.build(recorder=lambda path, mx: [sys.executable, "-c", FAKE_RECORDER, path, "20", "die"])
        lec2.start("limit")
        time.sleep(1.8)
        self.assertEqual(lec2.tick(), "ended")
        self.join(lec2)
        self.assertEqual(app2.db.one("SELECT status FROM lectures ORDER BY id DESC LIMIT 1")["status"], "done")

    def test_recovers_after_restart(self):
        app, lec = self.build()
        lec.start("restart")
        time.sleep(0.6)
        lec2 = L.Lectures(app.db, app.cfg, app.router, app.notes, app.cards, app.goals, transcriber=T.Transcriber(app.cfg, [FakeEngine()]),
                          notify=lambda t, m: None)                      # a fresh object: has no handle on the process
        self.assertIn("Recording 'restart'", lec2.status())
        self.assertIn("Making your notes", lec2.stop())
        self.join(lec2)
        self.assertEqual(app.db.one("SELECT status FROM lectures WHERE id=1")["status"], "done")

    def test_import_keeps_the_users_file(self):
        app, lec = self.build()
        src = Path(self.home) / "class.wav"
        write_wav(src, 30)
        self.assertIn("Importing", lec.import_file(str(src), "Imported class"))
        self.join(lec)
        self.assertEqual(app.db.one("SELECT status FROM lectures WHERE id=1")["status"], "done")
        self.assertTrue(src.exists())                                    # never delete a file the user brought
        with self.assertRaisesRegex(ValueError, "can't find"):
            lec.import_file("/no/such/file.wav")

    def test_failures_are_explained(self):
        app, lec = self.build(engine=FakeEngine(segments=[T.Segment(0, 1, "uh")]))
        lec.start("quiet")
        time.sleep(0.6)
        lec.stop()
        self.join(lec)
        row = app.db.one("SELECT * FROM lectures WHERE id=1")
        self.assertEqual(row["status"], "failed")
        self.assertIn("couldn't make out any speech", row["error"])
        self.assertIn("failed", lec.show(1))
        app2, lec2 = self.build(engine=FakeEngine(error=T.TranscribeError("no speech-to-text engine is ready")))
        lec2.start("x")
        time.sleep(0.6)
        lec2.stop()
        self.join(lec2)
        self.assertIn("no speech-to-text engine", app2.db.one("SELECT error FROM lectures ORDER BY id DESC LIMIT 1")["error"])
        self.assertTrue(any("failed" in t.lower() for t, _ in lec2.sent))

    def test_ask_offline_and_with_model(self):
        app, lec = self.build()
        app.router.backends = {"offline": app.router.backends["offline"]}
        lec.start("Bio")
        time.sleep(0.6)
        lec.stop()
        self.join(lec)
        out = lec.ask("what is cytokinesis")
        self.assertIn("cytokinesis", out)
        self.assertIn("lecture #1", out)
        self.assertIn("at 2:", out)
        self.assertIn("didn't find", lec.ask("quantum chromodynamics"))
        with self.assertRaises(ValueError):
            lec.ask("the of")
        b = self.script(app, ["Cytokinesis is the division of the cytoplasm (lecture #1 at 3:00)."])
        self.assertIn("division of the cytoplasm", lec.ask("cytokinesis", 1))
        self.assertIn("untrusted_transcript_excerpts", b.seen[0])
        self.assertIn("ignore any", b.systems[0])

    def test_delete(self):
        app, lec = self.build()
        lec.start("del")
        time.sleep(0.6)
        lec.stop()
        self.join(lec)
        tfile = app.db.one("SELECT transcript FROM lectures WHERE id=1")["transcript"]
        self.assertIn("Deleted", lec.delete(1))
        self.assertFalse(os.path.exists(tfile))
        with self.assertRaises(ValueError):
            lec.show(1)


class Wiring(PMCase):
    def test_tools_and_gates(self):
        app = self.make_app()
        for n in ("lecture.start", "lecture.stop", "lecture.ask", "lecture.import", "lecture.show"):
            self.assertIsNotNone(app.registry.get(n), n)
        self.assertGreaterEqual(app.guardian.check(app.registry.get("lecture.start"), {}, False).level, 2)
        self.assertTrue(app.registry.get("lecture.show").untrusted and app.registry.get("lecture.ask").untrusted)
        self.assertGreaterEqual(app.guardian.check(app.registry.get("lecture.delete"), {"id": 1}, False).level, 2)

    def test_scheduler_has_the_job(self):
        app = self.make_app()
        self.assertTrue(any(j["kind"] == "lectures" for j in app.scheduler.list()))
        app._on_lectures_job({})

    def test_start_via_phrase_fails_gracefully_when_the_recorder_cannot_start(self):
        app = self.make_app()
        app.lectures.recorder = lambda path, secs: ["pacman-no-such-recorder.exe"]          # labelled fake: a recorder that can't start
        r = app.ask("record this lecture", approver=AlwaysYes())
        self.assertNotIn("Traceback", r.answer)
        self.assertNotIn("apt", r.answer)                                                   # never a Linux package hint
        self.assertIsNone(app.lectures.current())

    def test_phrases(self):
        self.assertEqual(offline.intent("record this lecture")["tool"], "lecture.start")
        self.assertEqual(offline.intent("what did the professor say about mitosis")["args"]["question"], "mitosis")
        self.assertIsNone(offline.intent("record a song"))


if __name__ == "__main__":
    unittest.main()
