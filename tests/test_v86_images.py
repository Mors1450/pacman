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
            out = app.images.find_photo("donald trump", fetch=fetch, opener=opener, desktop=False)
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


def _png(w, h, pad=6000):
    """A minimal PNG header with the given size (enough for image_size) - labelled test data, not a viewable image."""
    import struct
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00" + b"0" * pad


def _jpeg(w, h, pad=6000):
    """JPEG SOI + APP0 + SOF0 carrying the size - labelled test data."""
    import struct
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, h, w, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8" + app0 + sof + b"0" * pad


class ChoosingAGoodPhoto(PMCase):
    """Several candidates are compared; the best one wins and is opened on the screen (all hosts here are labelled fakes)."""
    PAGE = "".join(
        '<div class="iusc" m="{&quot;murl&quot;:&quot;%s&quot;,&quot;purl&quot;:&quot;%s&quot;,&quot;t&quot;:&quot;%s&quot;}"></div>' % x
        for x in (("https://www.shutterstock.com/big.jpg", "https://www.shutterstock.com/p", "Lamborghini Aventador"),
                  ("https://a.example.org/tiny.jpg", "https://a.example.org/p", "Lamborghini Aventador"),
                  ("https://b.example.org/big.png", "https://cars.example.com/aventador", "Lamborghini Aventador SVJ"),
                  ("https://c.example.org/medium.jpg", "https://c.example.org/p", "a car")))
    IMAGES = {"big.jpg": _jpeg(4000, 2600), "tiny.jpg": _jpeg(320, 200), "big.png": _png(2560, 1440), "medium.jpg": _jpeg(1280, 720)}

    def opener(self, req, timeout=15):
        self.fetched.append(req.full_url)
        return _Resp(self.IMAGES[req.full_url.rsplit("/", 1)[1]])

    def test_compares_skips_stock_and_small_and_opens_the_winner(self):
        from unittest import mock
        app = self.make_app()
        self.fetched, shown = [], []
        with mock.patch("pacman_ai.computer.web.check_url"):
            out = app.images.find_photo("lamborghini aventador", fetch=lambda url, timeout=12: (url, 200, {}, self.PAGE),
                                        opener=self.opener, desktop=True, show=lambda p: shown.append(p) or "It's on your screen now (fake).")
        self.assertNotIn("https://www.shutterstock.com/big.jpg", self.fetched)          # watermarked stock: never even downloaded
        self.assertIn("2560x1440 photo from cars.example.com (https://cars.example.com/aventador)", out)
        self.assertIn("compared 3 photos", out)
        self.assertEqual(len(shown), 1)
        self.assertTrue(str(shown[0]).endswith(".png"))
        self.assertIn("It's on your screen now", out)

    def test_sizes_and_scores(self):
        from pacman_ai.intel import imagegen as G
        self.assertEqual(G.image_size(_png(2560, 1440)), (2560, 1440))
        self.assertEqual(G.image_size(_jpeg(1280, 720)), (1280, 720))
        self.assertEqual(G.image_size(b"\xff\xd8" + b"0" * 100), (0, 0))
        self.assertGreater(G.photo_score(1920, 1080, "x", "car"), G.photo_score(400, 300, "car", "car"))
        self.assertGreater(G.photo_score(1280, 720, "lamborghini", "lamborghini"), G.photo_score(1280, 720, "boat", "lamborghini"))
        self.assertTrue(G.stock_site("https://image.shutterstock.com/x.jpg"))
        self.assertFalse(G.stock_site("https://upload.wikimedia.org/x.jpg"))

    def test_show_on_desktop_checks_a_window_and_falls_back_to_edge(self):
        from pathlib import Path

        from pacman_ai.intel import imagegen as G
        p = Path(self.home) / "img-1.png"
        p.write_bytes(_png(10, 10))
        wins, edge = [], []

        def no_handler(path):
            raise OSError("no app associated")
        out = G.show_on_desktop(p, startfile=no_handler, find=lambda: wins, launch_edge=lambda path: (edge.append(path), wins.append((7, "img-1.png - Edge"))),
                                maximize=lambda h: None, wait=0.2)
        self.assertEqual(edge, [p])
        self.assertIn("Microsoft Edge (window 'img-1.png - Edge')", out)
        out = G.show_on_desktop(p, startfile=lambda path: None, find=lambda: [], launch_edge=lambda path: None, maximize=lambda h: None, wait=0.1)
        self.assertIn("couldn't confirm a window", out)                                # never says 'on your screen' without a window

    def test_routing(self):
        from pacman_ai.core.offline import intent
        for q, want in (("find me a lamborghini picture", "lamborghini"),
                        ("Open Chrome, search for Lamborghini Aventador pictures, find a good one and put it on my screen", "Lamborghini Aventador"),
                        ("put a picture of a lamborghini on my screen", "lamborghini")):
            self.assertEqual(intent(q)["tool"], "image.show", q)
            self.assertEqual(intent(q)["args"]["query"], want)
        for q in ("make a picture of a dragon", "take a screenshot", "open my pictures folder", "find photos i took yesterday"):
            self.assertNotEqual((intent(q) or {}).get("tool"), "image.show", q)
