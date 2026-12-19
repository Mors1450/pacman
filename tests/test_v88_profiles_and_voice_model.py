"""OpenJarvis-inspired named agent presets and the bundled offline Whisper model choice."""
from pathlib import Path
import tempfile
from unittest import mock

from base import PMCase
from pacman_ai.core.context import AGENT_PROFILES, agent_profile_section
from pacman_ai.interface.voice import Voice


class AgentProfiles(PMCase):
    def test_prompt_avoids_canned_empathy_and_false_self_learning_claims(self):
        app = self.make_app()
        system, _messages = app.context.build("Do you have feelings?", [], lean=True)
        self.assertIn("do not have feelings or consciousness", system.lower())
        self.assertIn("do not claim to learn from a chat", system.lower())

    def test_prompt_is_natural_and_allows_multi_step_tool_execution(self):
        app = self.make_app()
        system, _messages = app.context.build("handle this whole task", [], lean=True)
        self.assertIn("SOUND HUMAN, NOT SCRIPTED", system)
        self.assertIn("one tool action at a time", system.lower())
        self.assertIn("same run", system.lower())
        self.assertNotIn("one tool call per turn", system.lower())
        self.assertIn("do not stop after the first intermediate success", system.lower())
        self.assertIn("AVAILABLE TOOLS", system)
        self.assertIn("tools.find", system)

    def test_smalltalk_does_not_repeat_honorifics_or_service_desk_phrases(self):
        from pacman_ai.core.smalltalk import SmallTalk
        app = self.make_app()
        app.cfg.set("brain.smalltalk", True)
        smalltalk = SmallTalk(app.cfg)
        self.assertNotIn("sir", smalltalk.reply("how are you").lower())
        self.assertNotIn("at your service", smalltalk.reply("hello").lower())
        self.assertIn("personal assistant", smalltalk.reply("who are you").lower())

    def test_default_style_is_confident_and_plainspoken(self):
        from pacman_ai.core import style
        app = self.make_app()
        traits = style.get_traits(app.cfg)
        self.assertEqual(traits["formality"], 4)
        self.assertEqual(traits["verbosity"], 5)
        self.assertIn("natural, confident and plainspoken", style.compute(app.cfg).note().lower())

    def test_profiles_are_distinct_and_unknown_values_fail_closed_to_balanced(self):
        self.assertEqual(set(AGENT_PROFILES), {"balanced", "research", "coding"})
        self.assertIn("cite", agent_profile_section("research").lower())
        self.assertIn("inspect the existing project", agent_profile_section("coding").lower())
        self.assertEqual(agent_profile_section("unknown"), agent_profile_section("balanced"))
        for name in AGENT_PROFILES:
            self.assertIn("do not grant capabilities", agent_profile_section(name))

    def test_selected_profile_reaches_both_full_and_fast_context(self):
        app = self.make_app()
        for lean in (False, True):
            app.cfg.set("brain.agent_profile", "research")
            system, _messages = app.context.build("What is a good example of a research question?", [], lean=lean)
            self.assertIn("ACTIVE AGENT PROFILE (Research)", system)
            self.assertIn("compare evidence", system)

    def test_profile_setting_is_validated_and_visible_in_ai_settings(self):
        from pacman_ai.winapp.gui import coerce
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        html = (root / "pacman_ai" / "winapp" / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(coerce("brain.agent_profile", "coding"), "coding")
        with self.assertRaises(ValueError):
            coerce("brain.agent_profile", "arbitrary")
        self.assertIn('id="s-brain.agent_profile"', html)


class BundledSpeechModel(PMCase):
    def test_distilled_small_is_preferred_but_existing_custom_model_wins(self):
        from pacman_ai.interface import stt
        app = self.make_app()
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for name in ("distil-small.en", "base.en", "small.en"):
                folder = root / name
                folder.mkdir()
                (folder / "model.bin").write_bytes(b"model")
            with mock.patch("pacman_ai.winapp.platform.bundled", side_effect=lambda _folder, name: root.joinpath(name)):
                self.assertEqual(Path(stt.model_dir(app.cfg)).name, "distil-small.en")
                app.cfg.set("voice.whisper_model", str(root / "base.en"))
                self.assertEqual(Path(stt.model_dir(app.cfg)).name, "base.en")


class PakmanVoiceDefault(PMCase):
    def test_auto_voice_prefers_british_alan_but_respects_explicit_choice(self):
        app = self.make_app()
        with tempfile.TemporaryDirectory() as root:
            voices = Path(root) / "voices"
            voices.mkdir()
            for name in ("en_GB-alan-medium", "en_US-ryan-high", "en_US-lessac-high"):
                (voices / f"{name}.onnx").write_bytes(b"model")
            with mock.patch("pacman_ai.interface.voice.paths.home", return_value=Path(root)):
                voice = Voice(app.cfg, lambda _text: None)
                self.assertEqual(Path(voice.piper_model()).name, "en_GB-alan-medium.onnx")   # calm British Jarvis by default (user, 2026-12-08)
                app.cfg.set("voice.piper_voice", "en_US-ryan-high")
                self.assertEqual(Path(voice.piper_model()).name, "en_US-ryan-high.onnx")    # an explicit choice still wins

    def test_voice_setup_installs_the_british_default(self):
        """Owner decision 2026-12-18: British English is Pakman's default voice everywhere, also in `pacman-ai voice-setup`."""
        from pacman_ai.interface import voice_setup
        self.assertEqual(voice_setup.PIPER_FILES, ("en_GB-alan-medium.onnx", "en_GB-alan-medium.onnx.json"))
        self.assertEqual(voice_setup.VOICES["ryan"][1], "en_US-ryan-high")              # still offered, no longer the default

class VoiceConfigUpgrade(PMCase):
    def test_old_saved_voice_defaults_migrate_to_low_latency_and_no_filler(self):
        import json
        from pacman_ai.config import Config
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "config.json"
            path.write_text(json.dumps({"voice": {"chunk_bytes": 3200, "ack_after_secs": 1.4}}), encoding="utf-8")
            cfg = Config(path)
            self.assertEqual(cfg.get("voice.chunk_bytes"), 1600)
            self.assertEqual(cfg.get("voice.ack_after_secs"), 0.0)


class PakmanPerformance(PMCase):
    def test_performance_endpoint_returns_measured_latency_not_guesses(self):
        from types import SimpleNamespace
        from pacman_ai.core.latency import Latency
        from pacman_ai.winapp.gui import GuiApi
        latency = Latency()
        latency.add(path="model", total=3.0, build=0.25, llm=2.4, calls=2, slowest_call=1.6,
                    prompt_chars=5000, backend="ollama")
        api = GuiApi.__new__(GuiApi)
        api.app = SimpleNamespace(orchestrator=SimpleNamespace(latency=latency))
        result = api.performance()
        self.assertEqual(result["summary"]["requests"], 1)
        self.assertEqual(result["summary"]["p50"], 3.0)
        self.assertEqual(result["summary"]["avg_calls"], 2.0)
        self.assertTrue(result["advice"])
        self.assertIn("1 requests", result["text"])

    def test_performance_diagnostics_are_reachable_from_the_ai_page(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "pacman_ai" / "winapp" / "ui" / "index.html").read_text(encoding="utf-8")
        js = (root / "pacman_ai" / "winapp" / "ui" / "app.js").read_text(encoding="utf-8")
        gui = (root / "pacman_ai" / "winapp" / "gui.py").read_text(encoding="utf-8")
        self.assertIn('id="performance-summary"', html)
        self.assertIn("loadPerformance()", js)
        self.assertIn("/api/app/performance", js + gui)


class PakmanIdentity(PMCase):
    def test_system_prompt_uses_pakman_identity_not_jarvis_identity(self):
        app = self.make_app()
        system, _messages = app.context.build("hello", [], lean=True)
        self.assertIn("personal AI assistant (Pakman)", system)
        self.assertIn("Never call yourself Jarvis", system)

    def test_home_tab_and_visible_self_test_are_named_pakman(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "pacman_ai" / "winapp" / "ui" / "index.html").read_text(encoding="utf-8")
        js = (root / "pacman_ai" / "winapp" / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn('data-tab="pakman"', html)
        self.assertIn('id="tab-pakman"', html)
        self.assertIn("Pakman self-test", html)
        self.assertIn("name==='pakman'", js)
        self.assertNotIn('data-tab="jarvis"', html)
