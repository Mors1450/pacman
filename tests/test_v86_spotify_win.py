"""Spotify on Windows and 'stop the music' that never starts music. A FAKE Windows layer (labelled mock): Spotify's window
title is how Windows tells us the play state ('Artist - Song' playing, 'Spotify Premium' paused)."""
from unittest import mock

from base import PMCase


class FakeWin:
    def __init__(self, titles, after_play=None):
        self.titles, self.after_play, self.keys = list(titles), after_play, []

    def spotify_title(self):
        return self.titles[0] if len(self.titles) == 1 else self.titles.pop(0)

    @staticmethod
    def spotify_state(t):
        from pacman_ai.winapp.desktop_win import spotify_state
        return spotify_state(t)

    def media_smart(self, action):
        self.keys.append(action)
        if action == "play" and self.after_play:
            self.titles = [self.after_play]
        if action == "pause":
            self.titles = ["Spotify Premium"]
        return action


class SmartPause(PMCase):
    def test_stop_never_starts_music(self):
        from pacman_ai.winapp.desktop_win import media_smart
        taps = []
        self.assertEqual(media_smart("pause", lambda: "Spotify Premium", taps.append), "Spotify is already paused.")
        self.assertEqual(taps, [])                                             # the toggle key was NOT pressed
        self.assertEqual(media_smart("pause", lambda: "Drake - Headlines", taps.append), "Paused Spotify.")
        self.assertEqual(taps, [0xB3])
        self.assertIn("stop key", media_smart("stop", lambda: None, taps.append))
        self.assertEqual(taps[-1], 0xB2)                                       # another player: Stop, never the toggle
        self.assertIn("Already playing", media_smart("play", lambda: "Drake - Headlines", taps.append))


class SpotifyWindows(PMCase):
    def _svc(self, win):
        app = self.make_app()
        s = app.services
        s.win, s.force_windows, s.sleep = win, True, lambda *_: None
        opened = []
        s.startfile = opened.append
        return s, opened

    def test_top_hits_plays_by_itself(self):
        win = FakeWin(["Spotify Premium", "Spotify Premium", "Tate McRae - Sports car"])
        s, opened = self._svc(win)
        out = s._spotify_win("Today's Top Hits")
        self.assertEqual(opened, ["spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"])
        self.assertIn("Playing Tate McRae - Sports car", out)

    def test_song_found_on_the_web_and_started_with_play(self):
        win = FakeWin(["Spotify Premium"], after_play="Kendrick Lamar - Not Like Us")
        s, opened = self._svc(win)
        hits = [{"title": "Not Like Us - song and lyrics by Kendrick Lamar | Spotify", "url": "https://open.spotify.com/track/6AI3ezQ4o3HUoP6Dhudph3", "snippet": ""}]
        with mock.patch("pacman_ai.computer.web.search", return_value=hits):
            out = s._spotify_win("not like us")
        self.assertEqual(opened, ["spotify:track:6AI3ezQ4o3HUoP6Dhudph3"])
        self.assertIn("Playing Kendrick Lamar - Not Like Us", out)

    def test_wrong_song_resumed_is_paused_and_reported_honestly(self):
        win = FakeWin(["Spotify Premium"], after_play="Some Other - Old Song")
        s, opened = self._svc(win)
        hits = [{"title": "Not Like Us | Spotify", "url": "https://open.spotify.com/track/6AI3ezQ4o3HUoP6Dhudph3", "snippet": ""}]
        with mock.patch("pacman_ai.computer.web.search", return_value=hits):
            out = s._spotify_win("not like us")
        self.assertIn("press play", out)
        self.assertEqual(win.keys, ["play", "pause"])

    def test_nothing_found_opens_search(self):
        s, opened = self._svc(FakeWin(["Spotify Premium"]))
        with mock.patch("pacman_ai.computer.web.search", return_value=[]):
            out = s._spotify_win("some obscure thing")
        self.assertTrue(opened[0].startswith("spotify:search:"))
        self.assertIn("press play", out)


class PlayWithoutNamingSpotify(SpotifyWindows):
    def test_play_x_uses_spotify_when_it_is_running(self):
        win = FakeWin(["Spotify Premium", "Spotify Premium", "Drake - Headlines"])
        s, opened = self._svc(win)
        hits = [{"title": "Drake | Spotify", "url": "https://open.spotify.com/artist/3TVXtAsR1Inumwj472S9r4", "snippet": ""}]
        with mock.patch("pacman_ai.computer.web.search", return_value=hits):
            out = s._play_anywhere("some drake")
        self.assertEqual(opened, ["spotify:artist:3TVXtAsR1Inumwj472S9r4"])
        self.assertIn("Playing Drake - Headlines", out)


class FasterSpotify(SpotifyWindows):
    def test_second_time_needs_no_search_and_play_is_pressed_early(self):
        hits = [{"title": "Not Like Us - song and lyrics by Kendrick Lamar | Spotify", "url": "https://open.spotify.com/track/6AI3ezQ4o3HUoP6Dhudph3", "snippet": ""}]
        win = FakeWin(["Spotify Premium"], after_play="Kendrick Lamar - Not Like Us")
        s, opened = self._svc(win)
        waited = []
        s.sleep = waited.append
        with mock.patch("pacman_ai.computer.web.search", return_value=hits):
            self.assertIn("Playing Kendrick Lamar", s._spotify_win("Not like us"))
        self.assertLessEqual(sum(waited), 2.5)                                  # play pressed ~2 s in, not after 8 s
        win2 = FakeWin(["Spotify Premium"], after_play="Kendrick Lamar - Not Like Us")
        s.win = win2
        with mock.patch("pacman_ai.computer.web.search", side_effect=AssertionError("searched again")):
            self.assertIn("Playing Kendrick Lamar", s._spotify_win("not like  us"))
        self.assertEqual(opened[-1], "spotify:track:6AI3ezQ4o3HUoP6Dhudph3")
