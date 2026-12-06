"""'it doesn't recode or improve itself': real upgrades arrive as new builds, and Pakman now notices them by itself.
The update source is faked (labelled mock); downloading still verifies the published SHA-256 (tested in test_v80_windows)."""
import importlib
import os
import sys
import tempfile
from pathlib import Path

from base import PMCase


class BuildNumbers(PMCase):
    def test_a_newer_build_is_newer(self):
        from pacman_ai.winapp.updater import parse_version
        self.assertGreater(parse_version("4.2.0.57"), parse_version("4.2.0.56"))
        self.assertGreater(parse_version("4.2.0.57"), parse_version("4.2.0"))

    def test_build_stamp_sets_the_version(self):
        import pacman_ai
        stamp = Path(pacman_ai.__file__).parent / "_build.py"
        if stamp.exists():
            return                                                 # a real build tree: don't touch it
        try:
            stamp.write_text("BUILD = 57", encoding="utf-8")
            sys.modules.pop("pacman_ai._build", None)
            importlib.reload(pacman_ai)
            self.assertTrue(pacman_ai.__version__.endswith(".57"))
        finally:
            stamp.unlink()
            sys.modules.pop("pacman_ai._build", None)
            importlib.reload(pacman_ai)
        self.assertFalse(pacman_ai.__version__.endswith(".57"))


class NoticesUpdates(PMCase):
    def gui(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        hud = HudServer(app, port=0)
        self.addCleanup(lambda: None)
        return app, GuiApi(app, hud, on_quit=lambda: None)

    def test_card_appears_and_later_hides_that_version(self):
        app, g = self.gui()
        self.assertTrue(app.cfg.get("app.update_url").startswith("https://github.com/"))      # on by default now
        fake = lambda url: {"available": True, "version": "4.2.0.99", "url": "https://x/Pakman-Setup.exe", "sha256": "a" * 64, "notes": ""}
        self.assertEqual(g.check_for_update(fake)["version"], "4.2.0.99")
        self.assertEqual(g.state()["update"]["version"], "4.2.0.99")
        g.update_action({"action": "later"})
        self.assertIsNone(g.state()["update"])
        self.assertIsNone(g.check_for_update(fake))                                          # that version stays quiet
        newer = lambda url: dict(fake(url), version="4.2.0.100")
        self.assertEqual(g.check_for_update(newer)["version"], "4.2.0.100")                  # a newer one shows again

    def test_nothing_when_up_to_date_or_turned_off(self):
        app, g = self.gui()
        self.assertIsNone(g.check_for_update(lambda url: {"available": False, "version": "4.2.0"}))
        app.cfg.set("app.check_updates", False)
        self.assertIsNone(g.check_for_update(lambda url: {"available": True, "version": "9"}))
