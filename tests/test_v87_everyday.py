"""Everyday 'just do it' commands (the user: 'it cant do simple tasks', 'it cant pull stuff up')."""
import os
import time
from pathlib import Path
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext


class Everyday(PMCase):
    def call(self, app, tool, args):
        return app.registry.call(tool, args, CallContext(approver=AlwaysYes()))

    def test_latest_download_is_shown_not_run(self):
        app = self.make_app()
        home = Path(self.tmp if hasattr(self, "tmp") else __import__("tempfile").mkdtemp())
        dl = home / "Downloads"; dl.mkdir(parents=True, exist_ok=True)
        old = dl / "old.pdf"; old.write_text("x"); os.utime(old, (time.time() - 7200, time.time() - 7200))
        (dl / "new-setup.exe").write_text("x")
        (dl / "half.crdownload").write_text("x")
        opened = []
        with mock.patch.object(Path, "home", return_value=home), \
             mock.patch("pacman_ai.computer.desk.open_path", side_effect=lambda p: opened.append(p) or "ok"), \
             mock.patch("subprocess.Popen", side_effect=lambda a, **k: opened.append(a)):
            r = self.call(app, "files.latest_download", {})
        self.assertTrue(r.ok, r.output)
        self.assertIn("new-setup.exe", r.output)                       # newest finished file, not the half download
        self.assertIn("just now", r.output)
        if os.name == "nt":                                              # Explorer opens Downloads with the file highlighted
            self.assertEqual(opened[0][:2], ["explorer", "/select,"])
            self.assertTrue(opened[0][2].endswith("new-setup.exe"))
        else:
            self.assertEqual(opened, ["downloads"])                     # the folder is opened; the exe is NOT run

    def test_maps_and_directions_open_google_maps(self):
        app = self.make_app()
        import pacman_ai.computer.browser as b
        urls = []
        with mock.patch.object(b, "open_url", side_effect=lambda u: urls.append(u) or "opened"):
            self.assertIn("directions to the cn tower", self.call(app, "maps.open", {"place": "the cn tower", "how": "directions"}).output)
            self.assertIn("on the map", self.call(app, "maps.open", {"place": "toronto"}).output)
        self.assertEqual(urls, ["https://www.google.com/maps/dir/?api=1&destination=the+cn+tower", "https://www.google.com/maps/search/?api=1&query=toronto"])

    def test_now_playing_reads_any_app(self):
        app = self.make_app()
        from pacman_ai.winapp import desktop_win as dw
        out = "PMS\tChrome\tPlaying\tMrBeast\t$1 vs $1,000,000 Hotel Room\nPMS\tSpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify\tPaused\tDrake\tHeadlines\n"
        with mock.patch("os.name", "nt"), mock.patch.object(dw, "media_sessions", return_value=dw.parse_sessions(out)), \
             mock.patch.object(dw, "spotify_title", return_value="Spotify Premium"):
            self.assertEqual(self.call(app, "media.now", {}).output, "MrBeast - $1 vs $1,000,000 Hotel Room on Chrome.")
        with mock.patch("os.name", "nt"), mock.patch.object(dw, "media_sessions", return_value=[]), \
             mock.patch.object(dw, "spotify_title", return_value="Drake - Headlines"):
            self.assertIn("Drake - Headlines on Spotify", self.call(app, "media.now", {}).output)     # Spotify's window title as backup
        with mock.patch("os.name", "nt"), mock.patch.object(dw, "media_sessions", return_value=dw.parse_sessions(out.splitlines()[1])), \
             mock.patch.object(dw, "spotify_title", return_value=None):
            self.assertEqual(self.call(app, "media.now", {}).output, "Nothing is playing right now. Spotify is paused on Headlines.")

    @__import__("unittest").skipUnless(os.name == "nt", "real Windows media sessions")
    def test_real_media_sessions_query_runs(self):
        import subprocess
        from pacman_ai.winapp import desktop_win as dw
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", dw.SMTC_SCRIPT],
                           capture_output=True, text=True, timeout=30)
        if r.returncode:
            self.skipTest(f"Windows media-session API is unavailable in this desktop session: {r.stderr[-400:]}")
        self.assertIsInstance(dw.parse_sessions(r.stdout), list)

    def test_news_works_without_setup(self):
        from pacman_ai.intel.news import News
        app = self.make_app()
        self.assertEqual(app.news.feeds(), News.DEFAULT_FEEDS)

    def test_phrases(self):
        from pacman_ai.core import offline
        i = offline.intent
        self.assertEqual(i("pull up my downloads")["args"], {"path": "downloads"})
        self.assertEqual(i("pull up my photos")["args"], {"path": "pictures"})
        self.assertEqual(i("pull up my last download")["tool"], "files.latest_download")
        self.assertEqual(i("show me the news")["tool"], "news.headlines")
        self.assertEqual(i("what song is this")["tool"], "media.now")
        for phrase in ("press play", "press play for me", "now play it", "play the result"):
            self.assertEqual(i(phrase)["tool"], "media.control", phrase)
            self.assertEqual(i(phrase)["args"], {"action": "play"}, phrase)
        for phrase in ("click play", "click play for me", "click play on the song in Spotify"):
            self.assertEqual(i(phrase)["tool"], "ui.click", phrase)
            self.assertEqual(i(phrase)["args"], {"name": "Play"}, phrase)
        combo = i("yeah try to play man i need on Spotify but also clicking play for me")
        self.assertEqual(combo["tool"], "service.go")
        self.assertEqual(combo["args"], {"action": "play", "query": "man i need", "service": "spotify"})
        self.assertEqual(i("how do i get to union station")["args"], {"place": "union station", "how": "directions"})
        self.assertEqual(i("is my pc running hot")["tool"], "system.info")
        self.assertEqual(i("pull up the weather")["tool"], "weather.get")
        self.assertEqual(i("pull up a photo of donald trump")["tool"], "image.show")          # older rules still win
        self.assertEqual(i("show me e bikes under 2000")["tool"], "browser.pullup")
