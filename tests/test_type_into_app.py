"""'type hello in notepad' types into NOTEPAD - opened first when it isn't running - never 'hello in notepad' into whatever is
in front. The window is found by its program (process), so 'word' can't mean a browser tab titled 'Password'.
Unit tests with fake windows (labelled mocks); the real Notepad run is level 8 of tests/test_mission_bench_win.py (CI-Windows)."""
import unittest
from unittest import mock

from base import PMCase
from pacman_ai.core import offline


class Phrases(unittest.TestCase):
    def test_typing_into_a_named_program(self):
        i = offline.intent
        self.assertEqual(i("type hello in notepad")["args"], {"text": "hello", "app": "notepad"})
        self.assertEqual(i("type hello world into word")["args"], {"text": "hello world", "app": "word"})
        self.assertEqual(i("write 'buy milk' in sticky notes")["args"], {"text": "buy milk", "app": "sticky notes"})
        self.assertEqual(i("type print(1) in vs code")["args"], {"text": "print(1)", "app": "code"})
        self.assertEqual(i("enter 42 into excel")["args"], {"text": "42", "app": "excel"})
        self.assertEqual(i("type hello in the box in notepad")["args"], {"text": "hello in the box", "app": "notepad"})
        self.assertEqual(i("type my name")["args"], {"text": "my name"})                    # no program named: as before
        self.assertIsNone(i("write a poem in notepad"))                                     # composing, not typing: the model

    def test_open_then_an_action_is_not_two_apps(self):
        self.assertIsNone(offline.intent("open calculator and work out 5 times 7"))         # was: open an app 'work out 5 time 7'
        self.assertEqual(offline.intent("open notepad and chrome")["args"], {"names": "notepad, chrome"})


class Window(PMCase):
    """Fake windows (mock): (hwnd, title) with their program names."""
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.wins = [(1, "Password manager - Microsoft Edge"), (2, "Notes - Notepad")]
        self.procs = {1: "msedge.exe", 2: "notepad.exe"}
        from pacman_ai.winapp import closeapp, desktop_win
        from pacman_ai.core import observe
        self.typed, self.focused, self.front = [], [], 2
        for p in (mock.patch.object(desktop_win, "_windows", lambda: list(self.wins)),
                  mock.patch.object(desktop_win, "_proc_name", lambda h: self.procs.get(h, "")),
                  mock.patch.object(desktop_win, "window_pid", lambda h: 1000 + h),
                  mock.patch.object(desktop_win, "window_exists", lambda h: any(h == w for w, _t in self.wins)),
                  mock.patch.object(desktop_win, "focus_hwnd", lambda h, t, wait=5: self.focused.append(h)),
                  mock.patch.object(closeapp, "_class", lambda h: "Notepad"),
                  mock.patch.object(observe, "foreground_hwnd", lambda: self.front),
                  mock.patch.object(observe, "observe", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        from pacman_ai.computer import apps
        p = mock.patch.object(apps, "type_text", lambda t: self.typed.append(t) or f"typed {len(t)} characters")
        p.start()
        self.addCleanup(p.stop)

    def type(self, **a):
        return self.app.registry.get("app.type").fn(**a)

    def test_types_into_the_program_by_process_not_a_title(self):
        out = self.type(text="hi", app="notepad")
        self.assertEqual(self.typed, ["hi"])
        self.assertEqual(self.focused, [2])
        self.assertIn("into 'Notes - Notepad'", out)
        self.assertNotIn("opened", out)

    def test_word_never_means_a_page_titled_password(self):
        with self.assertRaises(RuntimeError) as e:
            self.type(text="hi", app="word", open="false")
        self.assertIn("no window open", str(e.exception))
        self.assertEqual(self.typed, [])                                          # nothing typed anywhere

    def test_not_running_is_opened_first_then_typed(self):
        opened = []

        def fake_open(name, args=""):
            opened.append(name)
            self.wins.append((3, "Document1 - Word"))
            self.procs[3] = "winword.exe"
            return "opened word"
        self.app.registry.get("app.open").fn  # exists
        with mock.patch.object(self.app.aliases, "resolve", lambda n: n), \
                mock.patch("pacman_ai.computer.apps.open_app", lambda n, a="": fake_open(n, a)):
            out = self.type(text="dear sir", app="word")
        self.assertEqual(opened, ["word"])
        self.assertTrue(out.startswith("opened word first, "))
        self.assertEqual(self.focused, [3])
        self.assertEqual(self.typed, ["dear sir"])

    def test_two_windows_the_front_one_else_ask(self):
        self.wins.append((4, "Other - Notepad"))
        self.procs[4] = "notepad.exe"
        self.front = 4
        self.type(text="a", app="notepad")
        self.assertEqual(self.focused, [4])
        self.front = 1                                                             # neither Notepad is in front: say which
        with self.assertRaises(RuntimeError) as e:
            self.type(text="b", app="notepad")
        self.assertIn("say which one", str(e.exception))
        self.assertEqual(self.typed, ["a"])


class Director(PMCase):
    def test_open_and_type_is_bound_to_the_program(self):
        from pacman_ai.core import director
        app = self.make_app()
        steps = director.parser_plan("open notepad and type hello there", offline.intent, app.registry)
        self.assertEqual([s["tool"] for s in steps], ["app.open", "app.type"])
        self.assertEqual(steps[1]["args"].get("app"), "notepad")
        self.assertEqual(steps[1]["args"].get("open"), "false")
        self.assertEqual(steps[1]["args"].get("window"), "notepad")

    def test_save_it_as_a_name_fills_save_as_with_the_full_path(self):
        from pacman_ai.core import director
        app = self.make_app()
        plan = lambda q: [(s["tool"], s["args"]) for s in director.parser_plan(q, offline.intent, app.registry)]   # noqa: E731
        self.assertEqual(plan("open notepad, type hello and save it as hello.txt")[2:],
                         [("app.key", {"combo": "ctrl+s", "window": "notepad"}),
                          ("dialog.file", {"path": "~/Desktop/hello.txt", "mode": "save"})])
        self.assertEqual(plan('type hi in notepad and save it as "my notes.txt" in documents'),
                         [("app.type", {"text": "hi", "app": "notepad"}), ("app.key", {"combo": "ctrl+s", "window": "notepad"}),
                          ("dialog.file", {"path": "~/Documents/my notes.txt", "mode": "save"})])
        # was: ONE transfer into a window called 'notepad and then save it as total.txt'
        self.assertEqual(plan("copy the total from invoice.txt into notepad and then save it as total.txt"),
                         [("xfer.copy", {"source": "file:invoice.txt", "what": "total", "dest": "window:notepad"}),
                          ("app.key", {"combo": "ctrl+s", "window": "notepad"}),
                          ("dialog.file", {"path": "~/Desktop/total.txt", "mode": "save"})])
        self.assertEqual(plan("type hello in notepad and save it")[1], ("app.key", {"combo": "ctrl+s", "window": "notepad"}))


if __name__ == "__main__":
    unittest.main()


class TransferIntoAProgram(Window):
    """xfer.copy into 'notepad' finds Notepad by its program (opened first if it isn't running), never a page titled like it.
    Fake windows and a fake paste (labelled mocks); the real run is benchmark level 9 (CI-Windows)."""
    test_types_into_the_program_by_process_not_a_title = None
    test_word_never_means_a_page_titled_password = None
    test_not_running_is_opened_first_then_typed = None
    test_two_windows_the_front_one_else_ask = None

    def test_dest_program_is_opened_and_read_back(self):
        from pacman_ai.winapp import uia, paste
        self.wins[:] = [(1, "Notepad tips - Microsoft Edge"), (5, "Order page - Microsoft Edge")]
        self.procs.update({1: "msedge.exe", 5: "msedge.exe"})
        pasted = {}

        def fake_open(name, args=""):
            self.wins.append((3, "Untitled - Notepad"))
            self.procs[3] = "notepad.exe"
            return "opened"
        els = {5: [{"type": "Text", "name": "Order number: ORD-1"}], 3: lambda: [{"type": "Document", "value": pasted.get(3, "")}]}
        with mock.patch.object(self.app.aliases, "resolve", lambda n: n), \
                mock.patch("pacman_ai.computer.apps.open_app", fake_open), \
                mock.patch.object(paste, "paste", lambda v, keep_clipboard=True: pasted.__setitem__(self.focused[-1], v) or "pasted"), \
                mock.patch.object(uia, "elements", lambda h, n=0: {"elements": els[h]() if callable(els[h]) else els[h]}):
            out = self.app.registry.get("xfer.copy").fn(source="window:order page", what="order number", dest="window:notepad")
        self.assertEqual(self.focused, [3])                                  # Notepad - not the Edge tab titled 'Notepad tips'
        self.assertEqual(pasted, {3: "ORD-1"})
        self.assertIn("opened notepad first", out)
        self.assertIn("Checked: 'Untitled - Notepad' now shows it.", out)


class ModelPlansOnOneScreen(unittest.TestCase):
    """A model's desktop steps run one after another and its typing goes to the app it opened (CI-measured: a 3B model's
    'open Notepad, type X, open Explorer' ran Explorer beside the typing). The model's steps are a literal (labelled fake)."""
    def test_bind_ui(self):
        from pacman_ai.core import director
        steps = [{"tool": "app.open", "args": {"name": "Notepad"}, "depends_on": []},
                 {"tool": "app.type", "args": {"text": "hi"}, "depends_on": []},
                 {"tool": "app.open", "args": {"name": "explorer"}, "depends_on": []},
                 {"tool": "weather.get", "args": {}, "depends_on": []}]
        out = director._bind_ui(steps)
        self.assertEqual(out[1]["args"], {"text": "hi", "window": "Notepad", "app": "notepad", "open": "false"})
        self.assertEqual(out[1]["depends_on"], [1])
        self.assertEqual(out[2]["depends_on"], [2])                    # Explorer waits for the typing
        self.assertEqual(out[3]["depends_on"], [])                     # a lookup still runs alongside


class BehindPakman(Window):
    """'press ctrl+z' typed into Pakman's chat box goes to the window behind Pakman, not into Pakman (fakes, labelled)."""
    test_types_into_the_program_by_process_not_a_title = None
    test_word_never_means_a_page_titled_password = None
    test_not_running_is_opened_first_then_typed = None
    test_two_windows_the_front_one_else_ask = None

    def test_keys_with_no_window_skip_pakmans_own(self):
        from pacman_ai.core import observe
        self.wins.append((9, "Pakman"))
        self.procs[9] = "msedge.exe"
        self.front = 9
        with mock.patch.object(observe, "user_window", lambda *a, **k: 2):
            out = self.type(text="hello")
        self.assertEqual(self.focused, [2])
        self.assertIn("the window behind Pakman", out)
        self.front = 2                                                             # your own app in front: as before
        self.focused.clear()
        self.type(text="x")
        self.assertEqual(self.focused, [])
        self.front = 9
        with mock.patch.object(observe, "user_window", lambda *a, **k: 0):
            with self.assertRaises(RuntimeError):
                self.type(text="y")
        self.assertEqual(self.typed, ["hello", "x"])
