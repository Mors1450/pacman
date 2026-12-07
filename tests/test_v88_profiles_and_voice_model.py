"""OpenJarvis-inspired named agent presets and the bundled offline Whisper model choice."""
from pathlib import Path
import tempfile
from unittest import mock

from base import PMCase
from pacman_ai.core.context import AGENT_PROFILES, agent_profile_section


class AgentProfiles(PMCase):
    def test_prompt_avoids_canned_empathy_and_false_self_learning_claims(self):
        app = self.make_app()
        system, _messages = app.context.build("Do you have feelings?", [], lean=True)
        self.assertIn("no feelings or consciousness", system)
        self.assertIn("don't claim to learn from a chat", system)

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

