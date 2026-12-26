"""PC scenes (blueprint 489/490): several settings change together, each is read back, and ending the scene restores the
exact earlier values. Settings are a labelled in-memory stand-in here; a real round trip (volume + theme) runs on Windows CI."""
import os
import unittest

from base import PMCase

from pacman_ai.winapp import scenes as S


def fake_ops(state, broken=()):
    """MOCK Windows settings: a dict; keys in `broken` ignore writes (like a setting Windows refuses)."""
    def op(k):
        return (lambda: state[k], (lambda v: None) if k in broken else (lambda v: state.__setitem__(k, v)))
    return {k: op(k) for k in ("dnd", "mute", "volume", "theme")}


class Scenes(PMCase):
    def test_movie_then_end_restores_everything(self):
        app = self.make_app()
        st = {"dnd": False, "mute": True, "volume": 35, "theme": "light"}
        sc = S.Scenes(app.cfg, app.audit, fake_ops(st))
        out = sc.start("movie")
        self.assertIn("Movie mode on: Do Not Disturb on, mute off, volume 70%, theme dark (checked)", out)
        self.assertEqual(st, {"dnd": True, "mute": False, "volume": 70, "theme": "dark"})
        st["volume"] = 90                                                     # you turn it up during the film
        self.assertIn("back to Do Not Disturb off, mute on, volume 35%, theme light (checked)", sc.end())
        self.assertEqual(st, {"dnd": False, "mute": True, "volume": 35, "theme": "light"})
        self.assertEqual(sc.end(), "No scene is on.")

    def test_switching_scenes_restores_first_and_survives_a_restart(self):
        app = self.make_app()
        st = {"dnd": False, "mute": False, "volume": 50, "theme": "light"}
        S.Scenes(app.cfg, None, fake_ops(st)).start("night")
        again = S.Scenes(app.cfg, None, fake_ops(st))                          # new object = Pakman restarted
        out = again.start("presentation")
        self.assertIn("Night mode off", out)
        self.assertEqual((st["theme"], st["volume"]), ("light", 50))
        again.end()
        self.assertEqual(st, {"dnd": False, "mute": False, "volume": 50, "theme": "light"})

    def test_a_refused_setting_is_reported(self):
        app = self.make_app()
        st = {"dnd": False, "mute": False, "volume": 50, "theme": "light"}
        out = S.Scenes(app.cfg, None, fake_ops(st, broken=("theme",))).start("movie")
        self.assertIn("Couldn't set: theme (reads light)", out)

    def test_custom_scene_and_unknown(self):
        app = self.make_app()
        app.cfg.set("scenes.custom", {"podcast": {"volume": 40, "dnd": True, "rm -rf": 1}})
        st = {"dnd": False, "mute": False, "volume": 10, "theme": "light"}
        sc = S.Scenes(app.cfg, None, fake_ops(st))
        self.assertIn("Podcast mode on: volume 40%, Do Not Disturb on", sc.start("podcast mode"))
        sc.end()
        self.assertIn("Scenes:", sc.start("disco"))


@unittest.skipUnless(os.name == "nt", "changes and restores real Windows settings")
class RealScene(unittest.TestCase):
    def test_night_mode_round_trip(self):
        import tempfile
        from pacman_ai.config import Config
        cfg = Config(os.path.join(tempfile.mkdtemp(), "c.json"))
        from pacman_ai.winapp import control_win as cw
        try:
            before_vol = cw.get_volume()
        except RuntimeError as e:
            self.skipTest(f"no audio endpoint: {e}")
        sc = S.Scenes(cfg, None)
        before = {k: get() for k, (get, _put) in sc.ops.items()}
        try:
            self.assertIn("(checked)", sc.start("night"))
        finally:
            sc.end()
        after = {k: get() for k, (get, _put) in sc.ops.items()}
        self.assertEqual(after["theme"], before["theme"])
        self.assertLessEqual(abs(after["volume"] - before_vol), 2)


if __name__ == "__main__":
    unittest.main()
