"""Bugs found in the user's own Pakman folder (linked PC, 2026-12-08):
 - piper_error.log: '"aɪ" is not a single codepoint' on every sentence -> no sound at all (voice file written by Piper 1.5)
 - config.json kept OLD shipped defaults forever: stt_engine "vosk" (Whisper never ran) and update_url "" (no updates)."""
import json
import os
import tempfile

from base import PMCase


class PiperVoiceFile(PMCase):
    def _voice(self, pmap):
        d = tempfile.mkdtemp()
        model = os.path.join(d, "en_GB-alan-medium.onnx")
        open(model, "wb").write(b"onnx")
        json.dump({"audio": {"sample_rate": 22050}, "piper_version": "1.5.0", "phoneme_type": "espeak", "phoneme_id_map": pmap},
                  open(model + ".json", "w", encoding="utf-8"), ensure_ascii=False)
        return model

    def test_piper_15_voice_gets_a_cleaned_settings_copy(self):
        from pacman_ai.interface.voice import piper_config
        model = self._voice({"a": [14], "ɪ": [74], "aɪ": [161], "oʊ": [165], " ": [3]})   # the shape of the user's alan voice
        conf = piper_config(model)
        self.assertIsNotNone(conf)
        fixed = json.load(open(conf, encoding="utf-8"))["phoneme_id_map"]
        self.assertEqual(fixed, {"a": [14], "ɪ": [74], " ": [3]})
        self.assertIn("aɪ", json.load(open(model + ".json", encoding="utf-8"))["phoneme_id_map"])   # original untouched

    def test_normal_voice_needs_nothing(self):
        from pacman_ai.interface.voice import piper_config
        self.assertIsNone(piper_config(self._voice({"a": [14], "ɪ": [74]})))

    def test_the_piper_command_uses_it(self):
        from unittest import mock
        from pacman_ai.interface import voice as V
        app = self.make_app()
        v = V.Voice(app.cfg, lambda *_: None)
        model = self._voice({"a": [14], "aɪ": [161]})
        with mock.patch.object(v, "engine", return_value="piper"), mock.patch.object(v, "piper_model", return_value=model), \
             mock.patch.object(v, "_piper_bin", return_value=["piper"]), mock.patch.object(v, "_player", return_value=["play"]):
            cmd, _ = v._tts_cmds("hi")
        self.assertIn("--config", cmd)
        self.assertTrue(cmd[cmd.index("--config") + 1].endswith("en_GB-alan-medium.onnx.json"))


class OldDefaultsMigrate(PMCase):
    def _cfg(self, saved):
        from pacman_ai.config import Config
        path = os.path.join(tempfile.mkdtemp(), "config.json")
        json.dump(saved, open(path, "w"))
        return Config(path)

    def test_users_saved_old_defaults_are_upgraded(self):
        c = self._cfg({"voice": {"stt_engine": "vosk", "piper_voice": "en_GB-alan-medium"}, "app": {"update_url": "", "check_updates": True}})
        self.assertEqual(c.get("voice.stt_engine"), "auto")                       # Whisper re-hears requests now
        self.assertTrue(c.get("app.update_url").startswith("https://github.com/"))  # updates are noticed now
        self.assertEqual(c.get("voice.piper_voice"), "en_GB-alan-medium")         # a real choice is kept
        self.assertEqual(c.get("config_version"), 3)

    def test_a_choice_made_after_the_migration_is_kept(self):
        c = self._cfg({"config_version": 3, "voice": {"stt_engine": "vosk"}, "app": {"update_url": ""}})
        self.assertEqual(c.get("voice.stt_engine"), "vosk")
        self.assertEqual(c.get("app.update_url"), "")


class CalmBritishJarvis(PMCase):
    """'we want a british calm jarvis voice' (2026-12-08)."""
    def test_alan_is_preferred_when_no_voice_is_chosen(self):
        from unittest import mock
        from pacman_ai.interface import voice as V
        app = self.make_app()
        app.cfg.set("voice.piper_voice", "")
        v = V.Voice(app.cfg, lambda *_: None)
        files = ["/v/en_US-ryan-high.onnx", "/v/en_GB-alan-medium.onnx", "/v/en_US-lessac-high.onnx"]
        with mock.patch.object(V.glob, "glob", return_value=files):
            self.assertTrue(v.piper_model().endswith("en_GB-alan-medium.onnx"))

    def test_old_fast_pace_becomes_calm_but_a_chosen_pace_is_kept(self):
        from pacman_ai.config import migrate
        self.assertEqual(migrate({"voice": {"speed": 1.15, "pause": 0.06}})["voice"], {"speed": 1.0, "pause": 0.14})
        self.assertEqual(migrate({"voice": {"speed": 1.3}})["voice"]["speed"], 1.3)

    def test_windows_voice_prefers_a_british_male(self):
        from pacman_ai.interface.voice import sapi_command
        script = sapi_command(1.0, 100)[-1]
        self.assertIn("en-GB", script)
        self.assertIn("Male", script)
        self.assertNotIn("en-GB", sapi_command(1.0, 100, "Microsoft Zira Desktop")[-1])   # an explicit choice wins

    def test_installer_bundles_alan(self):
        import pathlib
        ps = (pathlib.Path(__file__).resolve().parents[1] / "windows" / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("en_GB-alan-medium", ps)
        self.assertIn("en/en_GB/alan/medium", ps)
