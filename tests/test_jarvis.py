import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from base import AlwaysYes, PMCase
from pacman_ai.core import brain_setup, briefing
from pacman_ai.core.offline import intent
from pacman_ai.interface import voice_setup
from pacman_ai.interface.voice import Voice, clean_for_speech, split_sentences


class OfflineIntents(unittest.TestCase):
    def tool(self, text):
        r = intent(text)
        return (r or {}).get("tool"), (r or {}).get("args")

    def test_new_abilities(self):
        cases = {
            "good morning": "briefing.run", "volume up": "system.volume", "mute": "system.volume", "set volume to 40": "system.volume",
            "set a timer for 5 minutes": "reminder.add", "weather in London": "weather.get", "open github.com": "browser.open",
            "open firefox": "app.open", "type hello": "app.type", "press ctrl s": "app.key", "switch to terminal": "app.focus",
            "show alerts": "security.alerts", "cancel reminder 3": "reminder.cancel", "lock the screen": "system.lock",
            "pause": "media.control", "stop everything": "estop.trigger", "what's running": "system.processes"}
        for text, tool in cases.items():
            self.assertEqual(self.tool(text)[0], tool, text)
        self.assertEqual(self.tool("set volume to 40")[1], {"action": "set", "level": "40"})
        self.assertEqual(self.tool("press ctrl s")[1], {"combo": "ctrl+s"})
        self.assertIn("sir", intent("thanks")["final"])


class SpeechHelpers(PMCase):
    def test_clean_for_speech(self):
        t = clean_for_speech("**Done** ✔ see https://x.org/a?b=1 and `code`\n```python\nprint(1)\n```\n- item one")
        for bad in ("**", "✔", "http", "`", "print(1)", "- "):
            self.assertNotIn(bad, t)
        self.assertIn("Done", t)
        long = clean_for_speech("Sentence number one is here. " * 40, 100)
        self.assertLess(len(long), 160)
        self.assertTrue(long.endswith("on screen."))
        said = clean_for_speech("[[image:img-1.png]]\nI used browser.pullup and opened it [1]. Saved as C:\\Users\\me\\x.png\n\nSources:\n- https://a.org/x")
        self.assertEqual(said, "opened it.")                     # no tool names, paths, citations or source lists read out

    def test_split_sentences_merges_fragments(self):
        parts = split_sentences("Ok. Fine. This one is a longer sentence. Short.")
        self.assertTrue(all(len(p) >= 15 for p in parts))
        self.assertEqual(" ".join(parts).replace("  ", " "), "Ok. Fine. This one is a longer sentence. Short.")

    def test_wake_and_end_phrase_logic(self):
        v = Voice(self.make_app().cfg, lambda t: None)
        self.assertTrue(v.is_wake("hey pacman open firefox"))
        self.assertEqual(v.strip_wake("pac man open firefox"), "open firefox")
        self.assertEqual(v.strip_wake("hey pacman what time is it"), "what time is it")
        self.assertTrue(v.is_end_phrase("thank you"))
        self.assertTrue(v.is_end_phrase("That's all."))
        self.assertTrue(v.is_end_phrase("thanks pacman"))
        self.assertFalse(v.is_end_phrase("thank you for the file, now open it"))   # a real command that starts politely
        self.assertFalse(v.is_end_phrase("open firefox"))

    def test_speech_queue_order_followup_and_shutup(self):
        app = self.make_app()
        app.cfg.set("voice.follow_up_secs", 5)
        v = Voice(app.cfg, lambda t: None)
        spoken = []
        v.engine = lambda: "espeak-ng"
        v._say_now = lambda s: (spoken.append(s), time.sleep(0.01))
        v.listening = True
        v.speak("First sentence is right here. Second sentence follows it. Third and final one now.")
        for _ in range(100):
            if v.followup_active():
                break
            time.sleep(0.05)
        self.assertEqual(len(spoken), 2)                         # the short last sentence is merged, not spoken alone
        self.assertTrue(spoken[0].startswith("First"))
        self.assertIn("Third", spoken[-1])
        self.assertTrue(v.followup_active())                     # window opens after the last sentence
        v.shut_up()
        self.assertFalse(v.followup_active())
        spoken.clear()
        v.speak("typed answers should not open a window for replies.", follow=False)
        time.sleep(0.8)
        self.assertFalse(v.followup_active())

    def test_piper_command_is_built_when_available(self):
        app = self.make_app()
        model = Path(app.cfg.path).parent / "voice.onnx" if hasattr(app.cfg, "path") else Path(self.home) / "voice.onnx"
        model.write_text("x", encoding="utf-8")
        Path(str(model) + ".json").write_text('{"audio": {"sample_rate": 16000}}', encoding="utf-8")
        app.cfg.set("voice.piper_model", str(model))
        v = Voice(app.cfg, lambda t: None)
        v._piper_bin = lambda: ["piper"]
        v._player = lambda rate, vol=1.0: ["aplay", "-r", str(rate)]
        self.assertEqual(v.engine(), "piper")
        cmd, player = v._tts_cmds("hi")
        self.assertEqual(cmd, ["piper", "--model", str(model), "--output-raw", "--length_scale", "1.00", "--sentence_silence", "0.14"])   # calm Jarvis defaults
        app.cfg.set("voice.speed", 1.25)
        self.assertIn("0.80", v._tts_cmds("hi")[0])
        self.assertEqual(player, ["aplay", "-r", "16000"])


class SetupHelpers(unittest.TestCase):
    def test_zip_slip_is_blocked(self):
        d = Path(tempfile.mkdtemp())
        z = d / "bad.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("ok/file.txt", "fine")
            f.writestr("../evil.txt", "nope")
        with self.assertRaises(ValueError):
            voice_setup.safe_extract(z, d / "out")
        self.assertFalse((d / "evil.txt").exists())
        good = d / "good.zip"
        with zipfile.ZipFile(good, "w") as f:
            f.writestr("model/a.txt", "x")
        voice_setup.safe_extract(good, d / "out2")
        self.assertTrue((d / "out2" / "model" / "a.txt").exists())

    def test_model_recommendation_scales_with_ram(self):
        self.assertEqual(brain_setup.recommend(4)[0], "llama3.2:3b")
        self.assertEqual(brain_setup.recommend(8)[0], "llama3.1:8b")
        self.assertEqual(brain_setup.recommend(16)[0], "qwen2.5:14b")
        self.assertEqual(brain_setup.recommend(64)[0], "qwen2.5:32b")


class Briefing(PMCase):
    def test_briefing_contents(self):
        app = self.make_app()
        app.cfg.set("persona.address", "boss")
        app.goals.add("ship PacMan")
        app.reminders.add("in 2 hours to stretch")
        spoken, full = briefing.build(app)
        self.assertTrue(spoken.startswith(("Good morning, boss", "Good afternoon, boss", "Good evening, boss")))
        self.assertIn("ship PacMan", spoken)
        self.assertIn("stretch", spoken)
        self.assertNotIn("Guardian", spoken)                     # no internal security jargon in the briefing (user's request)
        self.assertIn("Reminders next 24h", full)
        self.assertTrue(spoken.endswith("What shall we do?"))

    def test_briefing_flags_security_problems(self):
        app = self.make_app()
        app.security.raise_alert("high", "test", "bad thing", "k")
        spoken, _ = briefing.build(app)
        self.assertIn("security thing worth a look", spoken.lower())

    def test_briefing_via_ask_and_slash_command(self):
        app = self.make_app()
        self.assertRegex(app.ask("good morning", approver=AlwaysYes()).answer, r"Good (morning|afternoon|evening)")   # not clock-dependent
        from pacman_ai.interface import commands
        self.assertIn("Good", commands.handle(app, "/briefing"))

    def test_persona_in_system_prompt(self):
        app = self.make_app()
        app.cfg.set("persona.address", "ma'am")
        system, _ = app.orchestrator.context.build("hello", []) if hasattr(app.orchestrator, "context") else (app.ctx.build("hello", []))
        self.assertIn("ma'am", system)
        self.assertIn("Jarvis", system)


if __name__ == "__main__":
    unittest.main()
