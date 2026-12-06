"""Making pictures. Uses a FAKE picture service (labelled mock) - no network in tests."""
import io
import struct
import types
import urllib.error
import zlib

from base import PMCase, AlwaysYes


def tiny_png():
    raw = b"\x00\xff\x00\x00"
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class _Resp(io.BytesIO):
    headers = {"Content-Type": "image/png"}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class T(PMCase):
    def _maker(self, app, fail_first=False):
        from pacman_ai.intel.imagegen import ImageMaker
        calls, sleeps = [], []

        def opener(req, timeout=120):
            calls.append(req.full_url)
            if fail_first and len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 402, "slow down", {"Retry-After": "5"}, None)
            return _Resp(tiny_png())
        app.images = ImageMaker(app.cfg, app.audit, opener=opener, sleep=sleeps.append)
        return calls, sleeps

    def test_generate_saves_and_serves_only_its_own_files(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        calls, sleeps = self._maker(app)
        out = app.images.generate("a neon tiger in the rain", "wide")
        self.assertIn("[[image:img-", out)
        self.assertIn("width=1024", calls[0])
        self.assertIn("safe=true", calls[0])
        self.assertIn("neon%20tiger", calls[0])
        name = out.split("[[image:")[1].split("]]")[0]
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        code, data, ctype = g.get("/api/app/image", {"name": [name]})
        self.assertEqual((code, ctype), (200, "image/png"))
        self.assertTrue(data.startswith(b"\x89PNG"))
        for bad in ("../config.json", "img-1.png", "..\\..\\x", name + "/../../x"):
            self.assertEqual(g.get("/api/app/image", {"name": [bad]})[0], 404)
        app.images.generate("second picture")
        self.assertTrue(sleeps and sleeps[0] > 40)                  # waits its turn for the free service

    def test_rate_limited_once_then_works(self):
        app = self.make_app()
        calls, sleeps = self._maker(app, fail_first=True)
        self.assertIn("[[image:", app.images.generate("a red car"))
        self.assertEqual(len(calls), 2)
        self.assertIn(5.0, sleeps)

    def test_routing_and_fast_path(self):
        from pacman_ai.core.offline import intent
        i = intent("generate a picture of a neon tiger in the rain")
        self.assertEqual((i["tool"], i["args"]["prompt"], i["args"]["size"]), ("image.generate", "a neon tiger in the rain", "square"))
        self.assertEqual(intent("make me a wide wallpaper of a cyberpunk city")["args"]["size"], "wide")
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        self._maker(app)
        r = app.ask("draw me a picture of a cat astronaut", approver=AlwaysYes())
        self.assertIn("[[image:", r.answer)

    def test_can_be_turned_off(self):
        app = self.make_app()
        self._maker(app)
        app.cfg.set("images.enabled", False)
        self.assertIn("turned off", app.images.generate("anything at all"))
