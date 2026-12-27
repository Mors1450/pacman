"""Your browser windows' tabs (blueprint 133). Window list, process names and UIA elements are faked for the logic; on Windows a
real Edge window with two tabs is listed and switched through UI Automation."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.winapp import browsertabs as B

WINDOWS = [(11, "Inbox - Gmail - Microsoft Edge"), (22, "Notepad"), (33, "YouTube - Google Chrome")]
PROCS = {11: "msedge.exe", 22: "notepad.exe", 33: "chrome.exe"}
TABS = {11: [("Inbox - Gmail", True), ("Bank login", False), ("New Tab", False)], 33: [("YouTube", True), ("Tab search", False)]}


def elements(state):
    def get(hwnd, n=400):
        return {"elements": [{"type": "TabItem", "name": name, "selected": sel, "rid": f"{hwnd}-{i}"}
                             for i, (name, sel) in enumerate(state[hwnd])] + [{"type": "Button", "name": "Close"}]}
    return get


class Logic(unittest.TestCase):
    def setUp(self):
        self.state = {k: list(v) for k, v in TABS.items()}

    def test_listing(self):
        wins = B.listing(WINDOWS, PROCS.get, elements(self.state))
        self.assertEqual([w["browser"] for w in wins], ["Edge", "Chrome"])          # Notepad isn't a browser
        out = B.describe(wins)
        self.assertIn("1. Inbox - Gmail  <- showing", out)
        self.assertIn("3. YouTube  <- showing", out)
        self.assertNotIn("New Tab", out)                                            # the '+' button, not a tab
        self.assertNotIn("Tab search", out)
        self.assertIn("No browser windows", B.describe([]))

    def test_switch_verifies_and_never_guesses(self):
        pressed = []

        def act(action, sel, hwnd):
            pressed.append((action, sel["name"], hwnd))
            self.state[hwnd] = [(n, n == sel["name"]) for n, _ in self.state[hwnd]]
            return {"ok": True}
        kw = dict(windows=WINDOWS, proc_name=PROCS.get, elements=elements(self.state), act=act, focus=lambda h: "ok")
        self.assertEqual(B.switch("bank", **kw), "Switched to 'Bank login' in Edge.")
        self.assertEqual(pressed[-1], ("invoke", "Bank login", 11))
        self.assertEqual(B.switch("3", **kw), "Switched to 'YouTube' in Chrome.")
        self.assertIn("More than one tab matches 'o'", B.switch("o", **kw))
        self.assertIn("No open browser tab matches 'netflix'", B.switch("netflix", **kw))
        self.assertEqual(len(pressed), 2)
        stuck = dict(kw, act=lambda *a: {"ok": True})                                 # pressed, but the strip didn't change
        self.assertIn("doesn't show as selected yet", B.switch("inbox", **stuck))

    def test_close_verifies_and_refuses_what_it_should(self):
        keys = []

        def act(action, sel, hwnd):
            self.state[hwnd] = [(n, n == sel["name"]) for n, _ in self.state[hwnd]]
            return {"ok": True}

        def press(combo):                                                           # MOCK Ctrl+W: the selected tab goes
            keys.append(combo)
            for h, tabs in self.state.items():
                if h == front[0]:
                    self.state[h] = [x for x in tabs if not x[1]] or tabs
        front = [11]
        kw = dict(windows=WINDOWS, proc_name=PROCS.get, elements=elements(self.state), act=act, focus=lambda h: "ok",
                  press=press, foreground=lambda: front[0], wait=0.3)
        out = B.close("bank", **kw)
        self.assertTrue(out.startswith("Closed 'Bank login' in Edge (checked"), out)
        self.assertIn("Ctrl+Shift+T", out)
        self.assertEqual(keys, ["ctrl+w"])
        self.assertNotIn("Bank login", [n for n, _ in self.state[11]])
        self.assertIn("only tab", B.close("youtube", **kw))                        # Chrome has one real tab left
        self.state[11] = [("Inbox - Gmail", True), ("Inbox - Outlook", False), ("New Tab", False)]
        self.assertIn("More than one tab matches 'inbox'", B.close("inbox", **kw))
        front[0] = 22                                                               # Notepad came to the front
        self.state[11] = [("Inbox - Gmail", True), ("Docs", False), ("New Tab", False)]
        self.assertIn("isn't in front", B.close("docs", **kw))
        self.assertEqual(keys, ["ctrl+w"])                                           # nothing pressed into Notepad
        front[0] = 11
        dud = dict(kw, press=lambda c: keys.append(c))                              # pressed, but nothing closed
        self.assertIn("is still in the tab strip", B.close("docs", **dud))

    def test_routing(self):
        self.assertEqual(offline.intent("what tabs do i have open")["tool"], "browser.my_tabs")
        self.assertEqual(offline.intent("switch to the youtube tab")["args"], {"tab": "youtube"})
        self.assertEqual((offline.intent("close the youtube tab")["tool"], offline.intent("close the youtube tab")["args"]),
                         ("browser.close_my_tab", {"tab": "youtube"}))
        self.assertEqual(offline.intent("close the current tab")["tool"], "app.key")
        self.assertEqual(offline.intent("list tabs in pakman's browser")["tool"], "browser.tabs")
        self.assertEqual(offline.intent("play youtube")["tool"], "service.go")


class Registered(PMCase):
    def test_risk(self):
        app = self.make_app()
        self.assertEqual(app.registry.get("browser.my_tabs").risk, 1)
        self.assertEqual(app.registry.get("browser.switch_tab").risk, 2)
        self.assertTrue(app.registry.get("browser.my_tabs").untrusted)
        self.assertEqual(app.registry.get("browser.close_my_tab").risk, 3)                  # asks first


def _edge():
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        p = Path(base or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if base and p.is_file():
            return str(p)
    return shutil.which("msedge.exe") or ""


@unittest.skipUnless(os.name == "nt" and _edge(), "a real Edge window on Windows")
class RealEdge(unittest.TestCase):
    def test_list_and_switch_real_tabs(self):
        prof = tempfile.mkdtemp(prefix="pm-edge-")
        pages = []
        for name in ("Pakman Tab Alpha", "Pakman Tab Bravo"):
            f = Path(prof) / f"{name.split()[-1]}.html"
            f.write_text(f"<!doctype html><title>{name}</title><p>{name}</p>", encoding="utf-8")
            pages.append(f.as_uri())
        p = subprocess.Popen([_edge(), f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                              "--disable-features=msEdgeSidebarV2", "--new-window", *pages])
        try:
            end, wins = time.time() + 60, []
            while time.time() < end:
                wins = [w for w in B.listing() if any("Pakman Tab" in t["name"] for t in w["tabs"])]
                if wins and sum("Pakman Tab" in t["name"] for t in wins[0]["tabs"]) >= 2:
                    break
                time.sleep(1)
            print("\nREAL TABS:\n" + B.describe(wins))
            self.assertTrue(wins, B.describe(B.listing()))
            names = [t["name"] for t in wins[0]["tabs"]]
            self.assertTrue(any("Alpha" in n for n in names) and any("Bravo" in n for n in names), names)
            showing = next(t["name"] for t in wins[0]["tabs"] if t["selected"])
            target = "Alpha" if "Bravo" in showing else "Bravo"
            out = B.switch(f"Pakman Tab {target}")
            print("REAL SWITCH:", out)
            self.assertTrue(out.startswith("Switched to"), out)
            now = next(t for w in B.listing() if w["hwnd"] == wins[0]["hwnd"] for t in w["tabs"] if t["selected"])
            self.assertIn(target, now["name"])
            other = "Bravo" if target == "Alpha" else "Alpha"
            out = B.close(f"Pakman Tab {other}")
            print("REAL CLOSE:", out)
            self.assertTrue(out.startswith(f"Closed 'Pakman Tab {other}'"), f"{out} | tabs now: {B.describe(B.listing())}")
            left = [t["name"] for w in B.listing() if w["hwnd"] == wins[0]["hwnd"] for t in w["tabs"]]
            self.assertFalse(any(other in n for n in left), left)
            self.assertTrue(any(target in n for n in left), left)
        finally:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            time.sleep(1)
            shutil.rmtree(prof, True)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(os.name == "nt", "a real Edge window")
class RealChromiumUIA(unittest.TestCase):
    """Blueprint 79: UI Automation inside a Chromium app (Edge). A control in a web page is found by name, invoked through
    ui.act, and the effect is read back from the window title - the page's own state, not Pakman's report."""

    def test_invoke_a_button_inside_edge(self):
        from pacman_ai.winapp import desktop_win as d
        from pacman_ai.winapp import uia
        prof = tempfile.mkdtemp(prefix="pm-edge-uia-")
        page = Path(prof) / "probe.html"
        page.write_text("<!doctype html><title>Pakman UIA Probe</title><button id=b>Pakman Probe Button</button>"
                        "<script>b.onclick=()=>{document.title='Pakman UIA Clicked'}</script>", encoding="utf-8")
        p = subprocess.Popen([_edge(), f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                              "--new-window", page.as_uri()])
        try:
            hwnd, end = 0, time.time() + 60
            while time.time() < end and not hwnd:
                hwnd = next((h for h, t in d._windows() if "Pakman UIA Probe" in t), 0)
                time.sleep(0.5)
            self.assertTrue(hwnd, "the Edge window never appeared")
            d.focus_hwnd(hwnd)
            r, last = None, None
            end = time.time() + 30                       # Chromium builds its accessibility tree once a UIA client asks
            while time.time() < end:
                try:
                    r = uia.act("invoke", {"name": "Pakman Probe Button", "type": "Button"}, hwnd)
                    break
                except uia.UiaError as e:
                    last = e
                    time.sleep(1)
            self.assertIsNotNone(r, f"UIA never found the page's button: {last}")
            title, end = "", time.time() + 10
            while time.time() < end and "Clicked" not in title:
                title = next((t for h, t in d._windows() if h == hwnd), "")
                time.sleep(0.25)
            self.assertIn("Pakman UIA Clicked", title)
            print(f"\nREAL CHROMIUM UIA: invoked the page's button through UI Automation; window title now {title!r}")
        finally:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            time.sleep(1)
            shutil.rmtree(prof, True)


class SelectionSettles(unittest.TestCase):
    """Chromium marks the clicked tab selected a moment later (CI-Windows run 52013737161): the read-back waits, reads only."""
    def test_late_selection_counts(self):
        reads = []

        def elements(hwnd, *a, **k):
            reads.append(1)
            sel = len(reads) >= 3
            return {"elements": [{"type": "TabItem", "name": "Late", "selected": sel},
                                 {"type": "TabItem", "name": "Other", "selected": not sel}]}
        self.assertTrue(B._selected_soon(1, "Late", elements, wait=2))
        self.assertGreaterEqual(len(reads), 3)
        reads.clear()
        self.assertFalse(B._selected_soon(1, "Never", elements, wait=0.3))


class EdgeExtras(unittest.TestCase):
    """Edge adds hover/status text to a tab's accessible name (CI-Windows run 52080448926). The tab is still that tab."""
    def test_clean_names(self):
        self.assertEqual(B.clean_name("Pakman Tab Alpha - Memory usage - 19.2 MB"), "Pakman Tab Alpha")
        self.assertEqual(B.clean_name("Lofi beats - YouTube - Audio playing"), "Lofi beats - YouTube")
        self.assertEqual(B.clean_name("Inbox - Gmail"), "Inbox - Gmail")                # a normal ' - ' title is kept

    def test_suffixed_selected_tab_counts_and_is_pressed_by_its_current_name(self):
        pressed, sel = [], {"v": False}

        def elements(hwnd, *a):
            name = "Alpha - Memory usage - 3.1 MB" if sel["v"] else "Alpha"
            return {"elements": [{"type": "TabItem", "name": name, "selected": sel["v"]},
                                 {"type": "TabItem", "name": "Bravo", "selected": not sel["v"]}]}

        def act(how, s, h):
            pressed.append((how, s["name"]))
            sel["v"] = True
        self.assertTrue(B._press_tab(1, "Alpha", act, elements))
        self.assertEqual(pressed, [("invoke", "Alpha")])
        self.assertEqual(B.tabs_of(1, elements)[0]["name"], "Alpha")
