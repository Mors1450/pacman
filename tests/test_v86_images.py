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


BING_IMG = ('<div class="iusc" m="{&quot;murl&quot;:&quot;https://upload.example.org/a.webp&quot;,&quot;purl&quot;:&quot;https://news.example.org/x&quot;}"></div>'
            '<div class="iusc" m="{&quot;murl&quot;:&quot;https://img.example.org/b.jpg&quot;,&quot;purl&quot;:&quot;https://www.example.com/story&quot;,&quot;t&quot;:&quot;B&quot;}"></div>')


class FindPhoto(PMCase):
    def test_pull_up_a_photo_downloads_a_real_photo_and_shows_it(self):
        from pacman_ai.core.offline import intent
        self.assertEqual(intent("pull up a phot of donald trump")["tool"], "image.show")
        app = self.make_app()
        jpeg = b"\xff\xd8\xff\xe0" + b"0" * 5000

        def opener(req, timeout=15):                              # labelled fake image host
            if req.full_url.endswith(".webp"):
                return _Resp(b"RIFF....WEBP" + b"0" * 5000)
            return _Resp(jpeg)
        fetch = lambda url, timeout=12: (url, 200, {}, BING_IMG)     # labelled fake Bing Images page
        from unittest import mock
        with mock.patch("pacman_ai.computer.web.check_url"):         # no DNS in the test sandbox
            out = app.images.find_photo("donald trump", fetch=fetch, opener=opener)
        self.assertTrue(out.startswith("[[image:img-"))
        self.assertIn("photo from www.example.com", out)              # the webp was skipped, the jpg shown, source named
        name = out.split("[[image:")[1].split("]]")[0]
        self.assertEqual(app.images.read(name)[1], "image/jpeg")

    def test_robot_page_falls_back_to_the_browser_then_to_opening_results(self):
        from unittest import mock
        app = self.make_app()
        fetch = lambda url, timeout=12: (url, 200, {}, "<html>are you a robot</html>")
        with mock.patch("webbrowser.open") as wb:
            out = app.images.find_photo("a capybara", fetch=fetch, opener=lambda *a, **k: _Resp(b""), browser_html=lambda u: "")
        self.assertIn("opened image results", out)
        self.assertTrue(wb.called)
