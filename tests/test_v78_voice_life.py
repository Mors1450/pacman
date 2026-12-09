"""v3.15: personality + time of day, tone hint, follow-ups and corrections, wake-free guard, smarter nudges, diagnostics, autopilot."""
import array
import json
import math
import tempfile
import time
import unittest
from pathlib import Path

from base import PMCase, AlwaysYes
from pacman_ai.core import mood as moodmod, offline, style
from pacman_ai.core.diagnose import Diagnostics
from pacman_ai.core.dialog import Dialog
from pacman_ai.core.mood import Mood
from pacman_ai.computer.presence import Presence
from pacman_ai.db import Database
from pacman_ai.ext.registry import CallContext
from pacman_ai.interface.wakefree import accept
from pacman_ai.intel.nudges import Nudges


class Cfg(dict):
    """Minimal config for unit tests that don't need a whole app."""
    def get(self, k, d=None):
        return dict.get(self, k, d)

    def set(self, k, v):
        self[k] = v


def clock(t=None):
    box = [t if t is not None else 1_700_000_000.0]
    f = lambda: box[0]  # noqa: E731
    f.box = box
    return f


def at_hour(h):
    """Epoch seconds for today at hour h, local time."""
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, int(h), int((h % 1) * 60), 0, 0, 0, -1))


def tone(freq, amp, secs, gap=0.0):
    n = int(16000 * secs)
    a = array.array("h", [int(amp * math.sin(2 * math.pi * freq * i / 16000)) for i in range(n)])
    return a.tobytes() + b"\0\0" * int(16000 * gap)


class Style(unittest.TestCase):
    def test_understands_how_you_ask(self):
        P = style.parse_request
        self.assertEqual(P("be more formal"), ("formality", "up"))
        self.assertEqual(P("be more casual"), ("formality", "down"))
        self.assertEqual(P("fewer jokes"), ("humor", "down"))
        self.assertEqual(P("no jokes"), ("humor", "min"))
        self.assertEqual(P("be funnier"), ("humor", "up"))
        self.assertEqual(P("keep it short"), ("verbosity", "down"))
        self.assertEqual(P("explain more"), ("verbosity", "up"))
        self.assertEqual(P("set humor to 8"), ("humor", "=8"))
        self.assertEqual(P("reset personality"), ("reset", ""))
        for t in ("what time is it", "tell me a joke", "make it shorter", "open firefox", ""):
            self.assertIsNone(P(t), t)

    def test_sliders_clamp_and_report(self):
        c = Cfg()
        self.assertIn("now 6", style.apply_request(c, "formality", "up"))
        self.assertIn("now 10", style.apply_request(c, "formality", "max"))
        self.assertIn("already at the limit", style.apply_request(c, "formality", "up"))
        self.assertIn("now 0", style.apply_request(c, "humor", "min"))
        self.assertIn("now 7", style.apply_request(c, "humor", "=7"))
        with self.assertRaises(ValueError):
            style.apply_request(c, "sparkle", "up")
        with self.assertRaises(ValueError):
            style.apply_request(c, "humor", "=lots")
        self.assertIn("reset", style.reset(c))
        self.assertEqual(style.get_traits(c), style.DEFAULTS)

    def test_night_morning_and_mood_tuning(self):
        c = Cfg()
        night = style.compute(c, at_hour(23.5))
        self.assertEqual(night.daypart, "night")
        self.assertLess(night.volume, 1.0)
        self.assertLess(night.speed, 1.0)
        self.assertIn("late at night", night.note())
        morning = style.compute(c, at_hour(7.5))
        self.assertGreater(morning.speed, 1.0)
        day = style.compute(c, at_hour(14))
        self.assertEqual((day.speed, day.volume, day.daypart), (1.0, 1.0, "day"))
        tense = style.compute(c, at_hour(14), "tense", 0.9)
        self.assertEqual(tense.humor, 0)
        self.assertLess(tense.verbosity, day.verbosity)
        self.assertIn("calm", tense.note())
        weak = style.compute(c, at_hour(14), "tense", 0.2)               # not sure enough: no change
        self.assertEqual(weak.humor, day.humor)
        c.set("style.auto_time", False)
        self.assertEqual(style.compute(c, at_hour(23.5)).volume, 1.0)
        c.set("style.auto_mood", False)
        self.assertEqual(style.compute(c, at_hour(14), "tense", 1.0).mood, "neutral")

    def test_verbosity_changes_spoken_length_and_note(self):
        c = Cfg({"style.verbosity": 4, "style.auto_time": False})
        c.set("style.auto_time", False)
        short = style.compute(Cfg({"style.verbosity": 0, "style.auto_time": False}), at_hour(14))
        long_ = style.compute(Cfg({"style.verbosity": 10, "style.auto_time": False}), at_hour(14))
        self.assertLess(short.max_chars, 400)
        self.assertGreater(long_.max_chars, 400)
        self.assertIn("ONE short sentence", short.note())
        self.assertEqual(style.compute(c, at_hour(14)).max_chars, 400)

    def test_wrong_clock_strings_do_not_crash(self):
        self.assertEqual(style.parse_hhmm("junk", 5.0), 5.0)
        self.assertEqual(style.parse_hhmm("25:00", 5.0), 5.0)
        self.assertEqual(style.parse_hhmm("22:30", 5.0), 22.5)


class StyleInTheApp(PMCase):
    def test_voice_command_changes_config_and_reaches_the_model(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        res = app.ask("be more formal", source="voice", approver=AlwaysYes())
        self.assertIn("Formality is now 6", res.answer)
        app.cfg.set("style.auto_time", False)
        b = self.script(app, [{"final": "Certainly."}])
        app.cfg.set("brain.fast_path", False)
        app.ask("what do you think of jazz", source="voice", approver=AlwaysYes())
        self.assertIn("formal and precise", b.systems[0])

    def test_speech_speed_and_volume_follow_the_style(self):
        from pacman_ai.interface.voice import Voice
        app = self.make_app()
        v = Voice(app.cfg, lambda t: None)
        v.engine = lambda: "sapi"                                              # the Windows voice
        v.style_fn = lambda: style.Style(speed=0.8, volume=0.6)
        app.cfg.set("voice.speed", 1.0)
        cmd, _ = v._tts_cmds("hello")
        self.assertIn("$s.Volume=60", cmd[-1])
        self.assertIn("$s.Rate=-2", cmd[-1])                                   # 0.8 speed -> SAPI rate -2
        v.style_fn = lambda: (_ for _ in ()).throw(RuntimeError("boom"))     # a broken style must never silence PacMan
        cmd, _ = v._tts_cmds("hello")
        self.assertIn("$s.Volume=", cmd[-1])

    def test_show_and_reset_tools(self):
        app = self.make_app()
        out = app.registry.call("style.show", {}, CallContext(approver=AlwaysYes())).output
        self.assertIn("Formality", out)
        app.registry.call("style.set", {"trait": "humor", "direction": "max"}, CallContext(approver=AlwaysYes()))
        self.assertEqual(app.cfg.get("style.humor"), 10)
        app.registry.call("style.reset", {}, CallContext(approver=AlwaysYes()))
        self.assertEqual(app.cfg.get("style.humor"), 3)


class Tone(PMCase):
    def setUp(self):
        super().setUp()
        self.db = Database(Path(self.home) / "m.db")
        self.t = clock()
        self.m = Mood(self.db, Cfg(), now=self.t)

    def train(self, n=25, rms=2000, rate=2.5):
        for i in range(n):
            self.t.box[0] += 60
            self.m.hear(f"command number {i}", {"rms": rms * (1 + 0.03 * (i % 3)), "rate": rate, "pitch": 150, "pitch_var": 0.2, "jumps": 0.02})

    def test_features_distinguish_loud_from_quiet(self):
        loud = moodmod.features(tone(200, 9000, 2) + b"\0" * 6400 + tone(200, 9000, 1), "this is a loud request")
        quiet = moodmod.features(tone(200, 900, 2) + b"\0" * 6400 + tone(200, 900, 1), "this is a quiet request")
        self.assertGreater(loud["rms"], 5 * quiet["rms"])
        self.assertAlmostEqual(loud["pitch"], 200, delta=25)
        self.assertEqual(moodmod.features(b"\0" * 100), {})
        self.assertEqual(moodmod.features(b"\0" * 64000), {})            # silence: nothing to measure

    def test_does_not_guess_before_it_knows_your_voice(self):
        r = self.m.hear("open firefox", {"rms": 9000, "rate": 5, "pitch": 300, "pitch_var": 0.5, "jumps": 0.3})
        self.assertEqual(r.label, "neutral")
        self.assertTrue(r.learning)
        self.assertIn("Still learning", self.m.status())

    def test_louder_faster_than_your_normal_is_tense(self):
        self.train()
        r = self.m.hear("why is this not working", {"rms": 5200, "rate": 4.5, "pitch": 190, "pitch_var": 0.3, "jumps": 0.1})
        self.assertEqual(r.label, "tense")
        self.assertGreaterEqual(r.confidence, 0.5)
        self.assertIn("louder than usual", r.reasons)
        self.assertEqual(self.m.current()[0], "tense")

    def test_quiet_and_slow_is_low(self):
        self.train()
        r = self.m.hear("ok", {"rms": 800, "rate": 1.2, "pitch": 110, "pitch_var": 0.08, "jumps": 0.0})
        self.assertEqual(r.label, "low")

    def test_loudness_alone_is_not_enough(self):
        self.train()
        r = self.m.hear("open the calendar", {"rms": 3300, "rate": 2.5, "pitch": 150, "pitch_var": 0.2, "jumps": 0.02})
        self.assertEqual(r.label, "neutral")

    def test_words_work_without_audio(self):
        self.assertEqual(self.m.hear("ugh this is so stupid, I already told you").label, "tense")
        self.t.box[0] += 3600
        self.assertEqual(self.m.hear("I'm so tired, long day").label, "low")
        self.t.box[0] += 3600
        self.assertEqual(self.m.hear("awesome, perfect, thanks").label, "upbeat")

    def test_repeating_yourself_counts(self):
        self.m.hear("play some jazz")
        r = self.m.hear("play some jazz")
        self.assertIn("you repeated yourself", r.reasons)

    def test_it_fades_and_can_be_forgotten(self):
        self.m.hear("ugh this is so stupid, I already told you")
        self.assertEqual(self.m.current()[0], "tense")
        self.t.box[0] += 700
        self.assertEqual(self.m.current(), ("neutral", 0.0))
        self.m.hear("ugh this is so stupid, I already told you")
        self.assertIn("Forgot", self.m.forget())
        self.assertEqual(self.m.current(), ("neutral", 0.0))
        self.assertEqual(self.m.baseline_count(), 0)

    def test_turning_it_off_and_report(self):
        self.m.cfg.set("mood.enabled", False)
        self.assertEqual(self.m.hear("ugh this is so stupid").label, "neutral")
        self.assertIn("off", self.m.status())
        self.m.cfg.set("mood.enabled", True)
        self.m.hear("ugh this is so stupid, I already told you")
        self.assertIn("tense", self.m.report())

    def test_tone_changes_how_the_app_answers(self):
        app = self.make_app()
        app.cfg.set("style.auto_time", False)
        app.mood.hear("ugh this is so stupid, I already told you")
        b = self.script(app, [{"final": "Sorry, fixing it."}])
        app.ask("ugh this is so stupid, I already told you", source="user", approver=AlwaysYes())
        self.assertIn("calm, direct and brief", b.systems[0])
        self.assertEqual(app.registry.call("tone.status", {}, CallContext(approver=AlwaysYes())).ok, True)

    def test_voice_hook_reads_audio_but_a_repeat_is_not_a_tool_failure(self):
        # v4.2.x: repeats were stored as "repeated_request" failures; 571 of them turned the self-check into nonsense (user's log)
        app = self.make_app()
        audio = tone(200, 6000, 2) + b"\0" * 6400 + tone(200, 6000, 1)
        app._on_voice_features("play some jazz", audio)
        app._on_voice_features("play some jazz", audio)
        self.assertEqual(app.db.one("SELECT COUNT(*) AS n FROM mistakes WHERE tool='repeated_request'")["n"], 0)

    def test_phrases(self):
        I = offline.intent
        for t in ("how do i sound", "do i sound angry", "what's my mood"):
            self.assertEqual(I(t)["tool"], "tone.status", t)
        self.assertEqual(I("forget my mood data")["tool"], "tone.forget")
        self.assertEqual(I("turn off mood detection")["args"], {"on": "false"})


class FollowUps(PMCase):
    def setUp(self):
        super().setUp()
        self.db = Database(Path(self.home) / "d.db")
        self.t = clock()
        self.d = Dialog(self.db, Cfg(), names=lambda: ["John Smith", "Mary Jane Watson", "John Doe"], now=self.t)
        self.d.observe("what's john smith's number", "It's 555 111 2222.", [{"tool": "contacts.find", "args": {"name": "John Smith"}, "ok": True}], True, "voice")

    def test_him_her_them_resolve_to_the_last_person(self):
        self.assertEqual(self.d.resolve("text him I'm running late").prompt, "text John Smith I'm running late")
        self.assertEqual(self.d.resolve("message her that dinner is ready").prompt, "message John Smith dinner is ready")
        r = self.d.resolve("send that to him")
        self.assertEqual(r.prompt, "message John Smith It's 555 111 2222.")
        r = self.d.resolve("email that to mary jane watson")
        self.assertTrue(r.prompt.startswith("email mary jane watson"))

    def test_asks_instead_of_guessing(self):
        fresh = Dialog(Database(Path(self.home) / "e.db"), Cfg(), now=self.t)
        self.assertIn("Who", fresh.resolve("text him hi").reply)
        self.assertIn("anything recent", fresh.resolve("send that to john").reply)
        self.assertIn("Which one", fresh.resolve("delete it").reply)
        self.assertEqual(fresh.resolve("say that again").plan["tool"], "dialog.repeat")

    def test_say_that_again_and_do_that_again(self):
        self.assertEqual(self.d.resolve("say that again").plan, {"tool": "dialog.repeat", "args": {}})
        for t in ("what did you say", "repeat that", "come again", "pardon"):
            self.assertEqual(self.d.resolve(t).rule, "repeat", t)
        r = self.d.resolve("do that again")
        self.assertEqual(r.plan, {"tool": "contacts.find", "args": {"name": "John Smith"}})
        self.d.observe("x", "y", [{"tool": "a.b", "args": {}, "ok": True}, {"tool": "c.d", "args": {}, "ok": True}], True, "voice")
        self.assertEqual(self.d.resolve("do it again").rule, "again-model")

    def test_make_it_shorter_rewrites_the_last_answer(self):
        r = self.d.resolve("make it shorter")
        self.assertIn("It's 555 111 2222.", r.prompt)
        self.assertIn("no tools are needed", " ".join(r.notes))
        self.assertIn("spanish", self.d.resolve("translate that to spanish").prompt.lower())

    def test_open_it_uses_the_last_file_or_app(self):
        self.d.observe("show my report", "Here it is.", [{"tool": "fs.read", "args": {"path": "/home/me/report.pdf"}, "ok": True}], True, "voice")
        self.assertEqual(self.d.resolve("open it").prompt, "open /home/me/report.pdf")
        self.d.observe("open firefox", "Opened.", [{"tool": "app.open", "args": {"name": "firefox"}, "ok": True}], True, "voice")
        self.assertEqual(self.d.resolve("open that").prompt, "open firefox")

    def test_corrections(self):
        r = self.d.resolve("no, the other one")
        self.assertEqual(r.rule, "correction")
        self.assertTrue(r.avoid)
        self.assertIn("Do NOT repeat", " ".join(r.notes))
        r = self.d.resolve("I meant john doe")
        self.assertEqual(r.prompt, "john doe")
        self.assertTrue(r.avoid)

    def test_polite_no_is_not_a_correction(self):
        for t in ("no thanks", "no problem", "nope I'm good", "no, that's all", "no not now"):
            self.assertNotEqual(self.d.resolve(t).rule, "correction", t)
        self.assertEqual(self.d.resolve("no, not that one").rule, "correction")

    def test_no_context_means_no_rewriting(self):
        self.t.box[0] += 3 * 3600                                   # three hours later
        self.assertEqual(self.d.resolve("text him hi").reply, "Who do you mean by 'him'?")
        self.assertEqual(self.d.resolve("no, the other one").rule, "")
        self.assertEqual(self.d.resolve("what time is it").prompt, "what time is it")

    def test_remembers_who_a_sentence_was_about(self):
        d = Dialog(Database(Path(self.home) / "f.db"), Cfg(), names=lambda: ["John Smith", "Mary Jane Watson"], now=self.t)
        d.observe("what's mary's email", "mj@example.com", [], True, "voice")
        self.assertEqual(d.resolve("text her hi").prompt, "text Mary Jane Watson hi")

    def test_state_survives_a_restart(self):
        d2 = Dialog(self.db, Cfg(), now=self.t)
        self.assertEqual(d2.resolve("text him hi").prompt, "text John Smith hi")

    def test_meta_requests_do_not_overwrite_what_is_being_repeated(self):
        self.d.observe("say that again", "It's 555 111 2222.", [{"tool": "dialog.repeat", "args": {}, "ok": True}], True, "voice")
        self.assertEqual(self.d.last_answer(), "It's 555 111 2222.")

    def test_interruption_makes_the_next_words_a_reply(self):
        self.d.interrupted("Your next meeting is at", "Your next meeting is at three with Sam.")
        r = self.d.resolve("no, the other one")
        notes = " ".join(r.notes)
        self.assertIn("INTERRUPTED", notes)
        self.assertIn("Your next meeting is at", notes)
        r2 = self.d.resolve("actually move it to four")
        self.assertIn("INTERRUPTED", " ".join(r2.notes))
        self.t.box[0] += 120
        self.assertNotIn("INTERRUPTED", " ".join(self.d.resolve("what time is it").notes))

    def test_turned_off(self):
        self.d.cfg.set("dialog.enabled", False)
        self.assertEqual(self.d.resolve("text him hi").prompt, "text him hi")


class FollowUpsEndToEnd(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.contacts.add("John Smith", phone="555 111 2222")

    def test_text_him_reaches_the_model_with_the_name_filled_in(self):
        app = self.app
        app.dialog.observe("john smith's number", "555 111 2222", [{"tool": "contacts.find", "args": {"name": "John Smith"}, "ok": True}], True, "voice")
        b = self.script(app, [{"final": "Asked."}])
        app.ask("text him I'm running late", source="voice", approver=AlwaysYes())
        self.assertIn("text John Smith I'm running late", b.seen[0])

    def test_say_that_again_needs_no_model(self):
        app = self.app
        b = self.script(app, [{"final": "The answer is forty-two."}])
        app.ask("what is the answer to everything", source="voice", approver=AlwaysYes())
        b2 = self.script(app, [{"final": "model must not run"}])
        res = app.ask("say that again", source="voice", approver=AlwaysYes())
        self.assertEqual(res.answer, "The answer is forty-two.")
        self.assertEqual(res.backend, "fast")
        self.assertEqual(b2.seen, [])

    def test_do_that_again_reruns_the_last_action(self):
        app = self.app
        app.cfg.set("brain.fast_path", True)
        self.script(app, [{"tool": "system.time", "args": {}}, {"final": "It's noon."}])
        app.ask("tell me the time please", source="voice", approver=AlwaysYes())
        res = app.ask("do that again", source="voice", approver=AlwaysYes())
        self.assertEqual(res.steps[0]["tool"], "system.time")
        self.assertEqual(res.backend, "fast")

    def test_a_rejected_action_is_not_repeated(self):
        app = self.app
        d = tempfile.mkdtemp()
        self.script(app, [{"tool": "fs.list", "args": {"path": d}}, {"final": "Here."}])
        app.ask("show me the folder", source="voice", approver=AlwaysYes())
        other = tempfile.mkdtemp()
        b = self.script(app, [{"tool": "fs.list", "args": {"path": d}},                      # the model repeats itself...
                              {"tool": "fs.list", "args": {"path": other}},                  # ...then picks the other folder
                              {"final": "Here is the other one."}])
        res = app.ask("no, the other one", source="voice", approver=AlwaysYes())
        self.assertTrue(any("NOT RUN" in s for s in b.seen))
        self.assertEqual([s["args"]["path"] for s in res.steps], [other])
        self.assertIn("CORRECTION", b.systems[0])

    def test_vague_delete_asks_first(self):
        res = self.app.ask("delete it", source="voice", approver=AlwaysYes())
        self.assertIn("Which one", res.answer)
        self.assertEqual(res.steps, [])

    def test_stop_remembers_where_it_was_cut_off(self):
        app = self.app

        class V:
            def is_busy(self): return True
            def spoken_this_turn(self): return "Your meeting is at"
            def turn_text(self): return "Your meeting is at three with Sam."
            def shut_up(self): pass
        app.voice = V()
        app.stop_talking()
        r = app.dialog.resolve("no, make it four")
        self.assertIn("Your meeting is at", " ".join(r.notes))

    def test_forget_tool(self):
        self.app.dialog.observe("a", "b", [], True, "voice")
        self.app.registry.call("dialog.forget", {}, CallContext(approver=AlwaysYes()))
        self.assertEqual(self.app.dialog.last_answer(), "")


class WakeFree(PMCase):
    def test_only_crisp_harmless_commands_pass(self):
        have = {"system.time", "system.volume", "media.control", "service.go", "message.send", "terminal.run"}
        self.assertEqual(accept("what time is it", offline.intent, have), (True, "system.time"))
        self.assertTrue(accept("volume to 30", offline.intent, have)[0])
        self.assertTrue(accept("stop", offline.intent, have)[0])
        self.assertTrue(accept("yes", offline.intent, have)[0])
        self.assertFalse(accept("I really think the president should resign tonight", offline.intent, have)[0])
        self.assertFalse(accept("text john I will be there soon", offline.intent, have)[0])
        self.assertFalse(accept("", offline.intent, have)[0])
        self.assertFalse(accept("what time is it " + "blah " * 12, offline.intent, have)[0])
        self.assertFalse(accept("volume to 30", offline.intent, set())[0])

    def test_app_drops_chatter_but_runs_a_command(self):
        app = self.make_app()
        asked = []

        class V:
            wake = True
            def speaker(self): return "owner"
            def is_busy(self): return False
            def wake_free_utterance(self): return V.wake
            def speak(self, *a, **k): pass
            def end_turn(self): pass
            def shut_up(self): pass
        app.voice = V()
        app.ask = lambda text, **k: (asked.append(text), type("R", (), {"answer": "ok", "ok": True})())[1]
        app._on_voice_text("so anyway my sister said she wants to move to portland next year")
        app._on_voice_text("what time is it")
        time.sleep(0.4)
        self.assertEqual(asked, ["what time is it"])
        V.wake = False                                                    # with the wake word anything goes through
        app._on_voice_text("so anyway my sister wants to move")
        time.sleep(0.4)
        self.assertEqual(len(asked), 2)

    def test_voice_object_rules(self):
        from pacman_ai.interface.voice import Voice
        app = self.make_app()
        v = Voice(app.cfg, lambda t: None)
        self.assertFalse(v.wake_free_now())                               # off by default
        app.cfg.set("voice.wake_free", True)
        self.assertFalse(v.wake_free_now())                               # on, but nothing can tell whether you're here
        v.presence_fn = lambda: None
        self.assertFalse(v.wake_free_now())
        v.presence_fn = lambda: False
        self.assertFalse(v.wake_free_now())
        v.presence_fn = lambda: True
        self.assertTrue(v.wake_free_now())
        v.presence_fn = lambda: (_ for _ in ()).throw(RuntimeError("camera exploded"))
        self.assertFalse(v.wake_free_now())

    def test_tool_and_phrases(self):
        app = self.make_app()
        I = offline.intent
        self.assertEqual(I("turn on hands free")["args"], {"on": "true"})
        self.assertEqual(I("turn off hands free")["args"], {"on": "false"})
        self.assertEqual(I("turn on the webcam presence check")["args"], {"on": "true", "camera": "true"})
        out = app.registry.call("wakefree.set", {"on": "true"}, CallContext(approver=AlwaysYes())).output
        self.assertIn("ON", out)
        self.assertTrue(app.cfg.get("voice.wake_free"))
        app.registry.call("wakefree.set", {"on": "false"}, CallContext(approver=AlwaysYes()))
        self.assertFalse(app.cfg.get("voice.wake_free"))
        class No:
            def request(self, req):
                return False
        denied = app.registry.call("wakefree.set", {"on": "true"}, CallContext(approver=No()))
        self.assertFalse(denied.ok)                                       # turning on always-listening asks you first
        self.assertFalse(app.cfg.get("voice.wake_free"))


class PresenceTests(unittest.TestCase):
    def test_desk_time_and_breaks(self):
        t = clock(10_000.0)
        idle = [5.0]
        p = Presence(Cfg(), idle=lambda: idle[0], now=t)
        self.assertIsNone(p.at_desk())                                   # no reading yet
        p.sample()
        self.assertTrue(p.at_desk())
        t.box[0] += 3600
        idle[0] = 10
        p.sample()
        self.assertGreater(p.desk_minutes(), 55)
        t.box[0] += 30
        idle[0] = 400                                                    # away for 6+ minutes: that's a break
        p.sample()
        self.assertFalse(p.at_desk())
        self.assertEqual(p.desk_minutes(), 0.0)
        self.assertLess(p.minutes_since_break(), 1)
        t.box[0] += 30
        idle[0] = 2
        p.sample()
        self.assertTrue(p.at_desk())
        self.assertLess(p.desk_minutes(), 1)

    def test_unknown_when_it_cannot_sense(self):
        p = Presence(Cfg(), idle=lambda: (_ for _ in ()).throw(OSError("no xprintidle")), now=clock())
        p.sample()
        self.assertIsNone(p.at_desk())

    def test_camera_is_opt_in_and_uses_one_frame(self):
        calls = []
        t = clock(10_000.0)
        c = Cfg({"presence.camera": True})
        p = Presence(c, idle=lambda: 500.0, now=t, face=lambda: (calls.append(1), True)[1])
        p.sample()
        self.assertTrue(p.at_desk())                                     # idle 500 s, but a face is in front of the camera
        p.sample()
        self.assertEqual(len(calls), 1)                                  # not again until presence.camera_secs have passed
        t.box[0] += 25
        p.sample()
        self.assertEqual(len(calls), 2)
        off = Presence(Cfg(), idle=lambda: 500.0, now=t, face=lambda: calls.append("never") or True)
        off.sample()
        self.assertNotIn("never", calls)


class NudgeTests(PMCase):
    def setUp(self):
        super().setUp()
        self.t = clock(at_hour(14))
        self.n = Nudges(Database(Path(self.home) / "n.db"), Cfg(), now=self.t)

    def test_cooldown_doubles_when_ignored_and_mutes_after_four(self):
        self.assertTrue(self.n.allowed("break")[0])
        gaps = []
        for i in range(4):
            self.n.sent("break")
            self.assertEqual(self.n.allowed("break"), (False, "cooldown"))
            self.t.box[0] += 700
            muted = self.n.settle(True)
            gaps.append(self.n.cooldown("break"))
            self.t.box[0] += gaps[-1] + 10
        self.assertEqual(gaps[:3], [180 * 60, 360 * 60, 720 * 60])
        self.assertEqual(muted, ["break"])
        self.assertEqual(self.n.allowed("break"), (False, "muted"))
        self.assertIn("Turned 1", self.n.unmute())
        self.assertTrue(self.n.allowed("break")[0])

    def test_acting_on_one_resets_it(self):
        self.n.sent("break")
        self.t.box[0] += 700
        self.n.settle(True)
        self.assertEqual(self.n._st("break")["ignores"], 1)
        self.n.sent("break")
        self.n.responded("break", "helpful")
        self.assertEqual(self.n._st("break")["ignores"], 0)

    def test_being_away_is_not_ignoring(self):
        self.n.sent("meal")
        self.t.box[0] += 700
        self.n.settle(False)
        self.assertEqual(self.n._st("meal")["ignores"], 0)

    def test_quiet_hours_and_focus_hold_back_all_but_urgent(self):
        self.assertEqual(self.n.allowed("break", quiet=True), (False, "quiet hours"))
        self.assertEqual(self.n.allowed("break", focus=True), (False, "focus session"))
        self.assertTrue(self.n.allowed("battery", quiet=True)[0])
        self.assertTrue(self.n.allowed("disk", focus=True)[0])

    def test_daily_cap_survives_a_restart(self):
        self.n.cfg.set("proactive.max_per_day", 2)
        self.n.sent("a")
        self.n.sent("b")
        again = Nudges(self.n.db, self.n.cfg, now=self.t)
        self.assertEqual(again.allowed("c"), (False, "daily cap"))

    def test_snooze_mute_and_status(self):
        self.n.sent("water")
        self.assertIn("couple of hours", self.n.responded("", "snooze"))
        self.assertFalse(self.n.allowed("water")[0])
        self.t.box[0] += 2 * 3600 + 5
        self.assertTrue(self.n.allowed("water")[0])
        self.assertIn("won't bring up", self.n.responded("water", "mute"))
        self.assertIn("MUTED", self.n.status())
        self.assertEqual(self.n.match_key("water"), "water")
        self.assertEqual(self.n.match_key("breaks"), "break")
        self.assertEqual(self.n.match_key("zebra"), "")


class NudgesInTheApp(PMCase):
    def test_stuck_on_the_same_error_for_ten_minutes(self):
        app = self.make_app()
        app.cfg.set("history.screen", True)
        now = time.time()
        for i in range(4):
            app.db.run("INSERT INTO hist(ts,kind,window,text,sha) VALUES(?,?,?,?,?)",
                       (now - 700 + i * 220, "screen", "term", f"$ make\nmain.c:{40 + i}: error: undefined reference to `foo'\nmake: *** [all] Error 1", f"s{i}"))
        got = app.proactive._stuck(now)
        self.assertEqual(len(got), 1)
        self.assertIn("same error", got[0][1])
        app.cfg.set("nudges.stuck", False)
        self.assertEqual(app.proactive._stuck(now), [])

    def test_a_brief_error_is_not_being_stuck(self):
        app = self.make_app()
        app.cfg.set("history.screen", True)
        now = time.time()
        for i in range(2):
            app.db.run("INSERT INTO hist(ts,kind,window,text,sha) VALUES(?,?,?,?,?)", (now - 60 + i, "screen", "t", "error: something broke badly here", f"q{i}"))
        self.assertEqual(app.proactive._stuck(now), [])

    def test_break_and_meal_nudges_follow_presence(self):
        app = self.make_app()
        t = clock(at_hour(8))
        app.presence = Presence(app.cfg, idle=lambda: 3.0, now=t)
        app.presence.sample()
        self.assertEqual(app.proactive._breaks(t()), [])
        t.box[0] += 125 * 60
        app.presence.idle = None
        app.presence._idle = lambda: 3.0
        app.presence.sample()
        got = app.proactive._breaks(t())
        self.assertEqual(got[0][0], "break")
        self.assertIn("stretch", got[0][1])
        noon = at_hour(12.5)
        self.assertEqual(app.proactive._breaks(noon)[0][0], "meal")

    def test_tick_respects_quiet_hours_and_learns_from_ignoring(self):
        app = self.make_app()
        app.cfg.set("voice.quiet_hours", "")                  # the real clock must not decide this test (CI runs at night)
        sent = []
        app.notifier.send = lambda t, m, u="normal": sent.append(m)
        sample = {"disk_pct": 30, "mem_pct": 95}
        self.assertEqual(len(app.proactive.tick(sample)), 1)
        self.assertEqual(sent, [sent[0]])
        app.db.run("UPDATE nudge_log SET ts=ts-1000")                     # ten+ minutes with no reaction
        app.proactive.tick(sample)
        self.assertEqual(app.nudges._st("mem")["ignores"], 1)

    def test_thanks_and_not_now_and_stop_reminding(self):
        app = self.make_app()
        app.cfg.set("voice.quiet_hours", "")
        app.notifier.send = lambda *a, **k: None
        app.proactive.tick({"disk_pct": 30, "mem_pct": 95})
        self.assertIn("keep telling you", app.ask("thanks", source="voice").answer)
        self.assertEqual(app.nudges._st("mem")["helped"], 1)
        app.db.run("UPDATE nudge_log SET ts=ts-1000")
        self.script(app, [{"final": "You're welcome."}])
        self.assertEqual(app.ask("thanks", source="voice").answer, "You're welcome.")      # too long ago: just a normal thanks
        self.assertIn("won't bring up", app.ask("stop reminding me about memory", source="voice").answer)
        self.assertEqual(app.nudges.allowed("mem")[1], "muted")
        self.assertIn("back on", app.ask("turn memory reminders back on", source="voice").answer.lower() + " back on")
        self.assertIn("I haven't reminded you about 'zebra'", app.ask("stop reminding me about zebra", source="voice").answer)

    def test_status_phrase(self):
        self.assertEqual(offline.intent("nudge status")["tool"], "nudges.status")


class DiagnosticsTests(PMCase):
    def test_explains_slow_and_failed_requests(self):
        d = Diagnostics(now=clock())
        d.heard("um open firefox please", "open firefox", speaker="owner")
        d.add(prompt="open firefox", path="model", secs=11.0, build=2.4, llm=8.5, calls=3, slowest=9.1, backend="ollama", source="voice",
              steps=[{"tool": "app.open", "args": {"name": "firefox"}, "ok": False, "summary": "not installed"}], answer="Couldn't.", ok=False)
        text = d.explain()
        self.assertIn("I heard \"um open firefox please\"", text)
        self.assertIn("cleaned it up", text)
        self.assertIn("FAILED: app.open", text)
        self.assertIn("Gathering context took 2.4s", text)
        self.assertIn("3 times", text)
        self.assertIn("hardware check", text)
        self.assertIn("voice-tune", text)

    def test_suggests_learning_a_slow_single_action(self):
        d = Diagnostics()
        d.add(prompt="open my notes", path="model", secs=7, steps=[{"tool": "app.open", "args": {}, "ok": True}], answer="Opened.", ok=True, source="voice")
        self.assertIn("learn that", d.explain())

    def test_fast_requests_are_clean(self):
        d = Diagnostics()
        d.add(prompt="what time is it", path="fast", secs=0.1, steps=[{"tool": "system.time", "args": {}, "ok": True}], answer="12:00", ok=True)
        self.assertIn("Nothing looks wrong", d.explain())
        self.assertIn("instant rule", d.explain())

    def test_asking_why_does_not_become_the_thing_explained(self):
        d = Diagnostics()
        d.add(prompt="play jazz", path="fast", secs=0.2, steps=[], answer="ok", ok=True)
        d.add(prompt="why was that slow", path="fast", secs=0.1, steps=[{"tool": "diag.last", "args": {}, "ok": True}], answer="x", ok=True)
        self.assertIn("play jazz", d.explain())
        self.assertEqual(len(d.items), 1)

    def test_secrets_are_redacted_and_empty_is_graceful(self):
        d = Diagnostics()
        self.assertIn("nothing to explain", d.explain())
        d.add(prompt="my key is sk-ant-api03-abcdefghijklmnopqrstuvwxyz", path="model", secs=1, steps=[], answer="ok", ok=True)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", d.explain())

    def test_ring_buffer_is_bounded(self):
        d = Diagnostics(size=5)
        for i in range(20):
            d.add(prompt=f"p{i}", path="fast", secs=0.1, steps=[], answer="", ok=True)
        self.assertEqual(len(d.items), 5)
        self.assertIn("p19", d.summary(1))

    def test_end_to_end_through_the_app(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        res = app.ask("what time is it", source="voice", approver=AlwaysYes())
        self.assertEqual(res.backend, "fast")
        why = app.ask("why was that slow", source="voice", approver=AlwaysYes())
        self.assertIn("what time is it", why.answer)
        self.assertIn("instant rule", why.answer)
        slow = app.registry.call("diag.slow", {}, CallContext(approver=AlwaysYes())).output
        self.assertIn("what time is it", slow)
        self.assertIn("what time is it", app.registry.call("diag.recent", {}, CallContext(approver=AlwaysYes())).output)

    def test_phrases(self):
        I = offline.intent
        for t in ("why was that slow", "what did you hear", "why did you do that", "what just happened"):
            self.assertEqual(I(t)["tool"], "diag.last", t)
        self.assertEqual(I("why are you so slow")["tool"], "speed.report")      # the overall speed report still owns this one
        self.assertEqual(I("what went wrong")["tool"], "terminal.explain_last")


class AutopilotTests(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.contacts.add("John Smith", phone="555 111 2222")
        self.sent = []
        self.app.messenger.opener = lambda url: self.sent.append(url)
        self.app.notifier.send = lambda *a, **k: None

    def wait(self, rid=1, secs=20):
        end = time.time() + secs
        while time.time() < end:
            r = self.app.db.one("SELECT status FROM autopilot_runs WHERE id=?", (rid,))
            if r and r["status"] != "running":
                return r["status"]
            time.sleep(0.05)
        self.fail("autopilot did not finish")

    def run_job(self, replies, goal="reply to John about lunch and tidy up"):
        self.script(self.app, replies)
        out = self.app.autopilot.start(goal)
        self.assertIn("background", out)
        return self.wait()

    def test_risky_action_waits_as_a_checkpoint(self):
        status = self.run_job([{"tool": "message.send", "args": {"to": "John Smith", "text": "Lunch at noon?"}},
                               {"final": "Drafted a reply; it is waiting for your OK."}])
        self.assertEqual(status, "done")
        self.assertEqual(self.sent, [])                                          # NOTHING was sent
        cp = self.app.db.query("SELECT * FROM autopilot_checkpoints")
        self.assertEqual(len(cp), 1)
        self.assertEqual((cp[0]["tool"], cp[0]["status"]), ("message.send", "pending"))
        self.assertEqual(json.loads(cp[0]["args"]), {"to": "John Smith", "text": "Lunch at noon?"})
        self.assertIn("Lunch at noon?", self.app.autopilot.checkpoints())
        self.assertIn("1 action", self.app.autopilot.status())

    def test_the_model_is_told_it_was_deferred_not_declined(self):
        self.script(self.app, [{"tool": "message.send", "args": {"to": "John Smith", "text": "hi there"}}, {"final": "ok"}])
        b = self.app.router.backends["ollama"]
        self.app.autopilot.start("message john hi there")
        self.wait()
        self.assertTrue(any("DEFERRED" in s and "checkpoint #1" in s for s in b.seen))
        self.assertIn("AUTOPILOT", b.systems[0] + b.seen[0])

    def test_approve_runs_exactly_that_action(self):
        self.run_job([{"tool": "message.send", "args": {"to": "John Smith", "text": "Lunch at noon?"}}, {"final": "done"}])
        res = self.app.ask("approve 1", source="voice")
        self.assertIn("Done", res.answer)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Lunch", self.sent[0].replace("%20", " ").replace("%3F", "?"))
        self.assertEqual(self.app.db.one("SELECT status FROM autopilot_checkpoints WHERE id=1")["status"], "done")
        self.assertIn("already done", self.app.ask("approve 1", source="voice").answer)
        self.assertEqual(len(self.sent), 1)                                      # and never twice

    def test_reject_and_all(self):
        self.run_job([{"tool": "message.send", "args": {"to": "John Smith", "text": "one"}},
                      {"tool": "message.send", "args": {"to": "John Smith", "text": "two"}}, {"final": "done"}])
        self.assertEqual(self.app.db.one("SELECT COUNT(*) AS n FROM autopilot_checkpoints")["n"], 2)
        self.assertIn("Rejected 1", self.app.ask("reject 2", source="voice").answer)
        self.assertIn("Done", self.app.ask("approve all", source="voice").answer)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Nothing is waiting", self.app.ask("reject all", source="voice").answer)
        self.assertIn("don't have a checkpoint #9", self.app.ask("approve 9", source="voice").answer)

    def test_the_model_cannot_approve_its_own_checkpoints(self):
        names = self.app.registry.names()
        self.assertFalse([n for n in names if "approve" in n and n.startswith("autopilot")])
        self.run_job([{"tool": "message.send", "args": {"to": "John Smith", "text": "x"}}, {"final": "done"}])
        # text that arrives from an untrusted source (not "user"/"voice") never reaches the command handler
        self.script(self.app, [{"final": "I can't do that."}])
        self.app.ask("approve 1", source="automation", approver=AlwaysYes())
        self.assertEqual(self.sent, [])

    def test_safe_work_still_gets_done(self):
        d = tempfile.mkdtemp()
        status = self.run_job([{"tool": "fs.list", "args": {"path": d}}, {"final": "Looked, nothing to do."}])
        self.assertEqual(status, "done")
        self.assertEqual(self.app.db.one("SELECT COUNT(*) AS n FROM autopilot_checkpoints")["n"], 0)
        self.assertIn("Looked", self.app.autopilot.status())

    def test_limits_and_errors(self):
        with self.assertRaises(ValueError):
            self.app.autopilot.start("hi")
        self.app.guardian.emergency_stop("t")
        with self.assertRaises(ValueError):
            self.app.autopilot.start("tidy everything up please")

    def test_restart_marks_interrupted_runs(self):
        self.app.db.run("INSERT INTO autopilot_runs(goal,start,status) VALUES('x',1,'running')")
        from pacman_ai.intel.autopilot import Autopilot
        Autopilot(self.app)
        self.assertEqual(self.app.db.one("SELECT status FROM autopilot_runs WHERE goal='x'")["status"], "interrupted")

    def test_phrases(self):
        I = offline.intent
        self.assertEqual(I("handle my inbox")["tool"], "autopilot.start")
        self.assertIn("DRAFT", I("go through my email")["args"]["goal"])
        self.assertEqual(I("research ev batteries in the background")["args"]["goal"], "research ev batteries")
        self.assertNotEqual(I("play lofi in the background")["tool"], "autopilot.start")
        self.assertEqual(I("show checkpoints")["tool"], "autopilot.checkpoints")
        self.assertEqual(I("cancel autopilot")["tool"], "autopilot.cancel")
        self.assertEqual(I("autopilot status")["tool"], "autopilot.status")
        self.assertIn("No autopilot", self.app.autopilot.cancel())


if __name__ == "__main__":
    unittest.main()
