"""Browser requests that misrouted (measured 2026-12-21): 'search google for X' searched 'google for X'; 'search amazon for X' the
same; 'open a new tab' opened a link called 'a new'; 'close this tab' fuzzy-closed a window titled 'this tab'; 'open the first
result' launched an app 'first result'; refresh / zoom weren't understood. Real parser, services list and key parser."""
from base import PMCase
from pacman_ai.core import offline
from pacman_ai.winapp.desktop_win import parse_combo


class BrowserPhrases(PMCase):
    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("search google for cheap flights to miami"), {"tool": "browser.google", "args": {"query": "cheap flights to miami"}})
        self.assertEqual(i("search amazon for headphones")["args"], {"action": "search", "service": "amazon", "query": "headphones"})
        self.assertEqual(i("search the web for python")["tool"], "browser.search")
        self.assertEqual(i("open a new tab")["args"], {"combo": "ctrl+t"})
        self.assertEqual(i("close this tab")["args"], {"combo": "ctrl+w"})
        self.assertEqual(i("close spotify"), {"tool": "app.close_all", "args": {"app": "spotify"}})   # the app, checked (2026-12-27), not a tab
        self.assertEqual(i("refresh the page")["args"], {"combo": "f5"})
        self.assertEqual(i("zoom in")["args"], {"combo": "ctrl+plus"})
        self.assertIsNone(i("open the first result"))
        self.assertEqual(i("open notepad")["args"], {"name": "notepad"})

    def test_zoom_keys_are_real_virtual_keys(self):
        self.assertEqual(parse_combo("ctrl+plus"), [0x11, 0xBB])
        self.assertEqual(parse_combo("ctrl+minus"), [0x11, 0xBD])


class MediaPhrases(PMCase):
    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("pause youtube"), {"tool": "media.control", "args": {"action": "pause"}})   # was a YouTube search for "pause"
        self.assertEqual(i("resume the video")["args"], {"action": "play"})
        self.assertEqual(i("play the next episode")["args"], {"action": "next"})
        self.assertEqual(i("put on some music while i work")["args"]["query"], "focus music")
        self.assertEqual(i("play taylor swift")["args"]["query"], "taylor swift")                    # real searches unchanged
