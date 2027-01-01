"""'this' = your selection (owner priority 5): read through UI Automation's TextPattern, never the clipboard; the window is the
one you're working in - never Pakman's own (an Edge app window, so a different process). Fakes are labelled; the real Edge
read is tests/test_selection_win.py (CI-Windows)."""
import unittest

from base import PMCase
from pacman_ai.core import offline, observe, xfer
from pacman_ai.winapp import selection


class Parse(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(selection.parse('{"text":"Hello\\r\\nthere\\u200b","source":"Document page","checked":3}'),
                         {"text": "Hello\nthere", "source": "Document page", "checked": 3})
        self.assertEqual(selection.parse("")["text"], "")
        self.assertEqual(selection.parse("garbage")["text"], "")

    def test_selected_text_and_honest_nothing(self):
        r = lambda h, n=4000: {"text": "picked" if h == 7 else "", "source": "", "checked": 1}   # noqa: E731 - fake reader
        self.assertEqual(selection.selected_text(reader=r, window=lambda: 7), "picked")
        self.assertEqual(selection.selected_text(reader=r, window=lambda: 0), "")
        with self.assertRaises(RuntimeError) as e:
            selection.describe(reader=r, window=lambda: 8, title_of=lambda h: "Report - Word")
        self.assertIn("nothing is selected in 'Report - Word'", str(e.exception))


class PakmansOwnWindow(unittest.TestCase):
    def test_the_edge_app_window_showing_pakman_is_skipped(self):
        titles = {1: "Pakman", 2: "Invoice - Microsoft Edge", 3: "Pakman"}
        procs = {1: "msedge.exe", 2: "msedge.exe", 3: "notepad.exe"}
        mine = lambda h: observe.is_pakman_app_window(h, titles.get, procs.get)    # noqa: E731
        self.assertTrue(mine(1))
        self.assertFalse(mine(2))
        self.assertFalse(mine(3))                                                  # a file called 'Pakman' in Notepad is yours
        got = observe.user_window(own_pid=99, foreground=lambda: 1, next_window={1: 2}.get, pid_of=lambda h: 50,
                                  usable=lambda h: True, mine=mine)
        self.assertEqual(got, 2)                                                   # the invoice behind Pakman


class Phrases(unittest.TestCase):
    def test_this_means_the_selection(self):
        i = offline.intent
        self.assertEqual(i("copy this into notepad")["args"], {"source": "selection", "what": "", "dest": "window:notepad"})
        self.assertEqual(i("put the selected text into notes.txt")["args"], {"source": "selection", "what": "", "dest": "file:notes.txt"})
        self.assertEqual(i("copy that to the clipboard")["args"], {"source": "selection", "what": "", "dest": "clipboard"})
        self.assertEqual(i("paste it into notepad")["args"], {"source": "clipboard", "what": "", "dest": "window:notepad"})
        self.assertEqual(i("read this to me")["tool"], "screen.selection")
        self.assertEqual(i("what have i selected")["tool"], "screen.selection")
        self.assertEqual(i("close this")["args"], {"action": "close"})             # was: close a window TITLED 'this'
        self.assertIsNone(i("click that"))                                          # was: click a control named 'that'
        self.assertIsNone(i("put this in the recycle bin"))                         # not a transfer
        self.assertEqual(i("move this to my other monitor")["tool"], "window.arrange")
        self.assertEqual(i("copy hello world to the clipboard")["args"], {"text": "hello world"})


class Transfer(PMCase):
    def test_selection_into_a_file_and_the_clipboard(self):
        got = {}
        out = xfer.transfer("selection", "", "file:notes.txt", selection_get=lambda: "line one\nline two",
                            to_file=lambda n, v: got.setdefault("file", (n, v)) and "Checked: notes.txt now contains it.")
        self.assertEqual(got["file"], ("notes.txt", "line one\nline two"))
        self.assertIn("from your selection", out)
        out = xfer.transfer("selection", "total", "clipboard", selection_get=lambda: "Item: tea\nTotal: $4.10",
                            to_clip=lambda v: got.setdefault("clip", v) and "Checked: the clipboard now has it.")
        self.assertEqual(got["clip"], "$4.10")
        with self.assertRaises(xfer.XferError) as e:
            xfer.transfer("selection", "", "clipboard", selection_get=lambda: "  ", to_clip=lambda v: "x")
        self.assertIn("nothing is selected", str(e.exception))
        with self.assertRaises(xfer.XferError):
            xfer.transfer("clipboard", "", "clipboard", clip_get=lambda: "x", to_clip=lambda v: "x")


if __name__ == "__main__":
    unittest.main()


class ThisInTools(PMCase):
    """'search this' / 'translate that': the tool reads your selection (fake reader, labelled) instead of the word 'this'."""
    def test_search_and_translate_use_the_selection(self):
        import os
        from unittest import mock
        app = self.make_app()
        with mock.patch.object(os, "name", "nt"), \
                mock.patch.object(selection, "describe", lambda n=4000, **k: "  quantum   tunnelling \n"):
            seen = {}
            with mock.patch("pacman_ai.computer.browser.web_search", lambda q, *a, **k: seen.setdefault("q", q) or "results"):
                app.registry.get("browser.search").fn(query="this")
            self.assertEqual(seen["q"], "quantum tunnelling")
            with mock.patch.object(app.translator, "translate", lambda t, to, src="": f"[{to}] {t.strip()}"):
                self.assertEqual(app.registry.get("translate").fn(text="that", to="spanish"), "[spanish] quantum   tunnelling")
            with mock.patch("pacman_ai.computer.browser.web_search", lambda q, *a, **k: seen.__setitem__("q", q) or "r"):
                app.registry.get("browser.search").fn(query="this weekend's weather")
            self.assertEqual(seen["q"], "this weekend's weather")                       # only the bare word means 'the selection'


class PageText(unittest.TestCase):
    """'read this article to me' / 'translate this page': the page's own text from UI Automation (fake elements, labelled)."""
    def test_page_text(self):
        from pacman_ai.winapp import findtext
        els = {"window": {"title": "News - Edge"}, "elements": [
            {"type": "Button", "name": "Back"}, {"type": "Text", "name": "Big headline"}, {"type": "Text", "name": "Big headline"},
            {"type": "Edit", "value": "hunter2", "password": True}, {"type": "Text", "name": "First paragraph\u200b."}]}
        got = findtext.page_text(hwnd=5, elements=lambda h, n=0: els)
        self.assertEqual(got["text"], "Big headline\nFirst paragraph.")       # no buttons, no repeats, never the password
        self.assertEqual(got["window"], "News - Edge")
        els["elements"].insert(0, {"type": "Edit", "name": "Address and search bar"})
        els["elements"].insert(1, {"type": "Document", "name": "News"})
        self.assertEqual(findtext.page_text(hwnd=5, elements=lambda h, n=0: els)["text"].splitlines()[0], "News")   # the page, not the chrome
        self.assertEqual(offline.intent("read this article to me")["tool"], "screen.page_text")
        self.assertEqual(offline.intent("read that to me")["tool"], "voice.read_last")      # 'that' = your last answer


class SelectionIsReadAsUtf8(unittest.TestCase):
    """MOCK subprocess (unit): the script asks PowerShell for UTF-8 and the answer is decoded as UTF-8. The real round trip
    with non-ASCII text is tests/test_selection_win.py (CI-Windows desktop acceptance)."""

    def test_both_ends_utf8(self):
        import base64
        from unittest import mock
        from pacman_ai.winapp import selection
        seen = {}

        def fake_run(argv, **kw):
            seen.update(kw)
            seen["script"] = base64.b64decode(argv[-1]).decode("utf-16-le")
            return mock.Mock(stdout='{"text":"caf\u00e9 \u2013 \u6771\u4eac","source":"Document","checked":1}')
        with mock.patch.object(selection.subprocess, "run", fake_run):
            self.assertEqual(selection.read(123)["text"], "caf\u00e9 \u2013 \u6771\u4eac")
        self.assertEqual(seen["encoding"], "utf-8")
        self.assertTrue(seen["script"].startswith("[Console]::OutputEncoding = [Text.Encoding]::UTF8"))
