import subprocess
import unittest
from unittest import mock
from base import AlwaysYes, PMCase
from pacman_ai.computer import desk
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import DenyApprover


class Desk(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def call(self, tool, args, ap=None):
        return self.app.registry.call(tool, args, CallContext(approver=ap or AlwaysYes()))

    def test_aliases(self):
        self.assertIn("now means", self.app.aliases.set("my editor", "code"))
        self.assertEqual(self.app.aliases.resolve("the editor"), "code")
        self.assertEqual(self.app.aliases.resolve("firefox"), "firefox")
        with mock.patch("pacman_ai.tools.apps.open_app", lambda n, a="": f"opened {n}"):
            self.assertEqual(self.call("app.open", {"name": "my editor"}).output, "opened code")
        self.assertIn("editor -> code", self.call("alias.list", {}).output)
        self.assertEqual(self.call("alias.set", {"alias": "music app", "app": "spotify"}).ok, True)
        self.assertEqual(self.app.aliases.resolve("my music app"), "spotify")

    def test_open_many_continues_after_failure(self):
        def fake(n, a=""):
            if n == "nope":
                raise FileNotFoundError("not found")
            return f"launched {n}"
        with mock.patch("pacman_ai.computer.desk.open_app", fake):
            out = desk.open_many("firefox, nope and code")
        self.assertIn("launched firefox", out); self.assertIn("nope: not found", out); self.assertIn("launched code", out)

    def test_wifi_off_and_power_and_kill_always_ask(self):
        with mock.patch("subprocess.Popen") as pm, mock.patch("pacman_ai.winapp.control_win._need"):   # labelled mocks: nothing really sleeps
            for tool, args in (("system.wifi", {"state": "off"}), ("system.power", {"action": "shutdown"}), ("app.kill", {"name": "firefox"})):
                r = self.call(tool, args, DenyApprover())
                self.assertTrue(r.denied, tool)
            self.assertEqual(pm.call_count, 0)
            self.assertTrue(self.call("system.power", {"action": "suspend"}).ok)
            self.assertEqual(pm.call_args[0][0], ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])

    def test_switches_validate_before_touching_windows(self):
        from pacman_ai.winapp import control_win as cw
        with mock.patch.object(cw, "wifi", return_value="Wi-Fi off") as wf, mock.patch.object(cw, "window", return_value="ok") as w:
            self.assertEqual(desk.wifi("off"), "Wi-Fi off")
            wf.assert_called_with(False)
            desk.window("maximize", "x; rm -rf ~")
            w.assert_called_with("maximize", "x; rm -rf ~")                   # one plain argument; control_win never builds a shell string
            with self.assertRaises(ValueError):
                desk.wifi("maybe")
            with self.assertRaises(ValueError):
                desk.media("rm -rf")
            self.assertEqual(wf.call_count, 1)

    def test_kill_refuses_dangerous_names(self):
        for n in ("lsass", "svchost.exe", "MsMpEng", "explorer", "sshd", "a b", "$(reboot)", "x"):
            with self.assertRaises(ValueError):
                desk.kill_app(n)

    def test_kill_shows_the_exact_targets_and_checks_afterwards(self):
        procs = [{"pid": 4100, "name": "chrome.exe", "exe": r"C:\Program Files\Google\Chrome\Application\chrome.exe"},
                 {"pid": 4200, "name": "chrome.exe", "exe": r"C:\Program Files\Google\Chrome\Application\chrome.exe"},
                 {"pid": 50, "name": "chromedriver.exe", "exe": "x"}]                       # labelled fake process list
        prev = desk.kill_preview("chrome", procs)
        self.assertIn("2 process(es) named chrome.exe", prev)
        self.assertIn("4100, 4200", prev)
        self.assertIn(r"Chrome\Application\chrome.exe", prev)                       # exact name: chromedriver is not included
        with mock.patch.object(desk, "_run", return_value=subprocess.CompletedProcess([], 0, "SUCCESS", "")):
            self.assertIn("checked: none left", desk.kill_app("chrome", procs_after=lambda: []))
            self.assertIn("still running", desk.kill_app("chrome", procs_after=lambda: procs[:1]))

    def test_intents(self):
        from pacman_ai.core.offline import intent as i
        cases = {"open downloads": ("app.open_path", {"path": "downloads"}), "open firefox and spotify": ("app.open_many", None),
                 "maximize": ("window.arrange", {"action": "maximize"}), "snap left": ("window.arrange", {"action": "left"}),
                 "put this window on the right": ("window.arrange", {"action": "right"}), "turn off wifi": ("system.wifi", {"state": "off"}),
                 "bluetooth on": ("system.bluetooth", {"state": "on"}), "brightness down": ("system.brightness", {"action": "down"}),
                 "set brightness to 40%": ("system.brightness", {"action": "set", "level": "40"}), "lock my screen": ("system.lock", {}),
                 "shut down": ("system.power", {"action": "shutdown"}), "restart my pc": ("system.power", {"action": "reboot"}),
                 "what's open": ("app.running", {}), "go to workspace 2": ("window.workspace", {"n": "2"}),
                 "open firefox": ("app.open", None), "open example.com and docs.python.org": ("browser.open", None)}
        for ph, (tool, args) in cases.items():
            r = i(ph)
            self.assertIsNotNone(r, ph)
            if ph != "open example.com and docs.python.org":
                self.assertEqual(r["tool"], tool, ph)
            if args is not None:
                self.assertEqual(r["args"], args, ph)


if __name__ == "__main__":
    unittest.main()
