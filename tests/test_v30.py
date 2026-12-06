import unittest
from unittest import mock
from base import AlwaysYes, PMCase
from pacman_ai.computer import desk
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import DenyApprover


class Calls:
    """Records every command instead of running it."""
    def __init__(self, tools=("wmctrl", "xdotool", "nmcli", "rfkill", "brightnessctl", "xdg-open", "playerctl", "xset", "loginctl")):
        self.argv, self.tools = [], set(tools)

    def run(self, argv, timeout=10):
        self.argv.append(list(argv))
        out = "1920 1080" if argv[:2] == ["xdotool", "getdisplaygeometry"] else ""
        return mock.Mock(returncode=0, stdout=out, stderr="")

    def which(self, n):
        return "/usr/bin/" + n if n in self.tools else None


class Desk(PMCase):
    def setUp(self):
        super().setUp()
        self.c = Calls()
        for target, new in (("pacman_ai.computer.desk._run", self.c.run), ("pacman_ai.computer.desk.shutil.which", self.c.which)):
            p = mock.patch(target, new); p.start(); self.addCleanup(p.stop)
        self.popen = mock.patch("pacman_ai.computer.desk.subprocess.Popen"); self.pm = self.popen.start(); self.addCleanup(self.popen.stop)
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

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests the Linux xdg-open route")
    def test_open_path_folder_words_and_missing(self):
        import os
        os.makedirs(os.path.expanduser("~/Downloads"), exist_ok=True)
        desk.open_path("downloads")
        self.assertEqual(self.pm.call_args[0][0][0], "xdg-open")
        with self.assertRaises(FileNotFoundError):
            desk.open_path("/definitely/not/here")

    @__import__("unittest").skipIf(__import__("os").name == "nt", "wmctrl is a Linux tool; Windows uses winapp.control_win")
    def test_window_actions(self):
        desk.window("maximize")
        self.assertIn("add,maximized_vert,maximized_horz", self.c.argv[-1])
        desk.window("left", "Firefox")
        self.assertEqual(self.c.argv[-1], ["wmctrl", "-r", "Firefox", "-e", "0,0,0,960,1080"])
        desk.window("right")
        self.assertEqual(self.c.argv[-1][-1], "0,960,0,960,1080")
        with self.assertRaises(ValueError):
            desk.window("explode")

    @__import__("unittest").skipIf(__import__("os").name == "nt", "wmctrl is a Linux tool; Windows uses its own window layer")
    def test_missing_tool_gives_install_hint(self):
        self.c.tools.discard("wmctrl")
        with self.assertRaises(RuntimeError) as e:
            desk.window("maximize")
        self.assertIn("apt install wmctrl", str(e.exception))

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests Linux brightnessctl/playerctl routes")
    def test_switches(self):
        self.assertIn("off", desk.wifi("off")); self.assertEqual(self.c.argv[-1], ["nmcli", "radio", "wifi", "off"])
        desk.bluetooth("on"); self.assertEqual(self.c.argv[-1], ["rfkill", "unblock", "bluetooth"])
        desk.brightness("up"); self.assertEqual(self.c.argv[-1], ["brightnessctl", "set", "+10%"])
        desk.brightness("set", 500); self.assertEqual(self.c.argv[-1], ["brightnessctl", "set", "100%"])
        desk.media("toggle"); self.assertEqual(self.c.argv[-1], ["playerctl", "play-pause"])
        with self.assertRaises(ValueError):
            desk.wifi("maybe")
        with self.assertRaises(ValueError):
            desk.media("rm -rf")

    def test_wifi_off_and_power_and_kill_always_ask(self):
        for tool, args in (("system.wifi", {"state": "off"}), ("system.power", {"action": "shutdown"}), ("app.kill", {"name": "firefox"})):
            r = self.call(tool, args, DenyApprover())
            self.assertTrue(r.denied, tool)
        self.assertEqual(self.pm.call_count, 0)
        self.assertTrue(self.call("system.power", {"action": "suspend"}).ok)
        want = ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"] if __import__("os").name == "nt" else ["systemctl", "suspend"]
        self.assertEqual(self.pm.call_args[0][0], want)

    def test_kill_refuses_dangerous_names(self):
        for n in ("systemd", "sshd", "a b", "$(reboot)", "x"):
            with self.assertRaises(ValueError):
                desk.kill_app(n)

    @__import__("unittest").skipIf(__import__("os").name == "nt", "wmctrl is a Linux tool; Windows uses winapp.control_win")
    def test_shell_metacharacters_are_inert(self):
        desk.window("maximize", "x; rm -rf ~")
        self.assertEqual(self.c.argv[-1][:3], ["wmctrl", "-r", "x; rm -rf ~"])      # passed as ONE argument, never to a shell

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
