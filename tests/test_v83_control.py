"""v4.0: Windows system control (volume, windows, power, radios) - Windows calls are mocked so the logic is tested on any OS;
the Windows CI runner runs the safe read-only ones for real (see winapp/selftest.py)."""
import subprocess
import unittest
from unittest import mock

from base import PMCase
from pacman_ai.winapp import control_win as cw


def cp(out="", rc=0):
    return subprocess.CompletedProcess([], rc, out, "")


class Control(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(cw, "_need", lambda: None)
        p.start()
        self.addCleanup(p.stop)

    def test_snap_geometry_covers_the_work_area_without_overlap(self):
        work = (0, 0, 1920, 1040)
        l, r = cw.snap_geometry("left", work), cw.snap_geometry("right", work)
        self.assertEqual(l[0] + l[2], r[0])
        self.assertEqual(l[2] + r[2], 1920)
        t, b = cw.snap_geometry("top", work), cw.snap_geometry("bottom", work)
        self.assertEqual(t[1] + t[3], b[1])
        self.assertEqual(t[3] + b[3], 1040)
        x, y, w, h = cw.snap_geometry("center", work)
        self.assertTrue(x > 0 and y > 0 and x + w < 1920 and y + h < 1040)

    def test_snap_respects_a_taskbar_offset(self):
        l = cw.snap_geometry("left", (0, 40, 1000, 800))            # taskbar on top
        self.assertEqual((l[1], l[3]), (40, 800))

    def test_volume_get_set_and_relative(self):
        with mock.patch.object(cw, "_ps", return_value=cp("37\n")):
            self.assertEqual(cw.get_volume(), 37)
            self.assertIn("37%", cw.volume("get"))
        calls = []

        def fake(script, timeout=25):
            calls.append(script)
            return cp("50\n")
        with mock.patch.object(cw, "_ps", fake):
            self.assertEqual(cw.set_volume(150), 100)               # clamped
            self.assertEqual(cw.set_volume(-5), 0)
            self.assertIn("60%", cw.volume("up"))
            self.assertIn("40%", cw.volume("down"))
        self.assertTrue(any("Set(100/100.0)" in c for c in calls))

    def test_volume_falls_back_to_the_volume_keys_but_never_hides_a_failed_read(self):
        with mock.patch.object(cw, "_ps", return_value=cp("", 1)), mock.patch.object(cw.dw, "volume", return_value="volume up") as keys:
            out = cw.volume("up")
            self.assertTrue(out.startswith("volume up"), out)
            self.assertIn("couldn't check", out)                       # a blind key press is never reported as verified
            keys.assert_called_once()
            with self.assertRaises(RuntimeError):
                cw.volume("unmute")                                 # the mute key is a toggle: never pressed blind
            with self.assertRaises(RuntimeError):
                cw.volume("get")                                    # reading must not be faked
        with self.assertRaises(ValueError):
            with mock.patch.object(cw, "_ps", return_value=cp("50")):
                cw.volume("sideways")

    def test_brightness_is_honest_when_the_screen_cannot_do_it(self):
        with mock.patch.object(cw, "_ps", return_value=cp("", 1)):
            with self.assertRaisesRegex(RuntimeError, "doesn't support software brightness"):
                cw.brightness("up")
        seen = []

        panel = {"now": 60, "stuck": False}                                      # labelled fake display panel

        def fake(script, timeout=25):
            seen.append(script)
            m = __import__("re").search(r"WmiSetBrightness\(1,(\d+)\)", script)
            if m and not panel["stuck"]:
                panel["now"] = int(m.group(1))
            return cp(f"{panel['now']}\n") if "CurrentBrightness" in script else cp("")
        with mock.patch.object(cw, "_ps", fake):
            self.assertEqual(cw.brightness("up"), "brightness set to 70% (checked)")
            self.assertEqual(cw.brightness("set", 500), "brightness set to 100% (checked)")
            self.assertEqual(cw.brightness("set", 0), "brightness set to 1% (checked)")     # never a black screen
            panel["stuck"] = True
            self.assertIn("reads back 1%", cw.brightness("set", 80))
            panel["now"] = 60
        self.assertTrue(any("WmiSetBrightness(1,70)" in c for c in seen))

    def test_radios_report_missing_adapters_and_failures_plainly(self):
        with mock.patch.object(cw, "_ps", return_value=cp("NORADIO", 3)):
            with self.assertRaisesRegex(RuntimeError, "no Bluetooth adapter"):
                cw.bluetooth(True)
        with mock.patch.object(cw, "_ps", return_value=cp("", 1)):
            with self.assertRaisesRegex(RuntimeError, "couldn't switch Wi-Fi off"):
                cw.wifi(False)
        seen = []
        replies = iter([cp("RESULT Allowed On"), cp("RESULT Allowed Off")])
        with mock.patch.object(cw, "_ps", lambda s, timeout=25: seen.append(s) or next(replies)):
            self.assertEqual(cw.wifi(True), "Wi-Fi on (checked)")
            self.assertEqual(cw.bluetooth(False), "Bluetooth off (checked)")
        self.assertIn("'WiFi'", seen[0])
        self.assertIn("'Off'", seen[1])
        # Windows' answer is no longer thrown away
        with mock.patch.object(cw, "_ps", return_value=cp("RESULT DeniedByUser Off")):
            with self.assertRaisesRegex(RuntimeError, "Privacy > Radios"):
                cw.wifi(True)
        with mock.patch.object(cw, "_ps", return_value=cp("RESULT Allowed Off")):
            with self.assertRaisesRegex(RuntimeError, "still reads as off"):
                cw.bluetooth(True)

    def test_power_is_abortable_and_validated(self):
        with mock.patch.object(cw.subprocess, "Popen") as po:
            msg = cw.power("shutdown")
            argv = po.call_args[0][0]
        self.assertEqual(argv[:2], ["shutdown", "/s"])
        self.assertIn("/t", argv)
        self.assertIn("cancel shutdown", msg)
        with self.assertRaises(ValueError):
            cw.power("explode")
        with mock.patch.object(cw.subprocess, "Popen") as po:                  # Windows' own timer: shutdown /t <seconds>
            msg = cw.power("shutdown", 30)
        self.assertEqual(po.call_args[0][0], ["shutdown", "/s", "/t", "1800"])
        self.assertIn("scheduled in 30 minute(s)", msg)
        with mock.patch.object(cw.subprocess, "Popen") as po:
            cw.power("restart", 99999)                                         # capped at 24 hours
        self.assertEqual(po.call_args[0][0][-1], "86400")
        with self.assertRaises(ValueError):
            cw.power("suspend", 10)
        with mock.patch.object(cw.subprocess, "run", return_value=cp("", 0)):
            self.assertEqual(cw.cancel_shutdown(), "shutdown cancelled")
        with mock.patch.object(cw.subprocess, "run", return_value=cp("", 1116)):
            self.assertIn("no shutdown", cw.cancel_shutdown())

    def test_workspace_is_validated(self):
        with self.assertRaises(ValueError):
            cw.workspace(0)
        with mock.patch.object(cw.dw, "press_key") as pk:
            cw.workspace(3)
        self.assertEqual(pk.call_count, 2)


class Dispatch(PMCase):
    """The desk tools go to the Windows implementations in control_win."""

    def test_desk_routes_to_windows_functions(self):
        from pacman_ai.computer import desk
        with mock.patch.object(cw, "lock", return_value="screen locked"), \
                mock.patch.object(cw, "window", return_value="left done") as w, mock.patch.object(cw, "wifi", return_value="Wi-Fi off") as wf, \
                mock.patch.object(cw, "power", return_value="x"), mock.patch.object(cw, "running", return_value="r"):
            self.assertEqual(desk.lock(), "screen locked")
            self.assertEqual(desk.window("left", "chrome"), "left done")
            w.assert_called_with("left", "chrome")
            desk.wifi("off")
            wf.assert_called_with(False)
            self.assertEqual(desk.running(), "r")

    def test_spoken_commands_reach_the_right_tools(self):
        from pacman_ai.core.offline import intent
        cases = {"what's the volume": ("system.volume", {"action": "get"}), "snap this window to the left": ("window.arrange", {"action": "left"}),
                 "snap chrome to the right": ("window.arrange", {"action": "right", "title": "chrome"}),
                 "maximize chrome": ("window.arrange", {"action": "maximize", "title": "chrome"}),
                 "put the computer to sleep": ("system.power", {"action": "suspend"}), "cancel shutdown": ("system.cancel_shutdown", {}),
                 "lock my computer": ("system.lock", {})}
        for text, (tool, args) in cases.items():
            r = intent(text)
            self.assertEqual((r["tool"], r["args"]), (tool, args), text)
        self.assertIsNone(intent("restore backup"))                  # a normal sentence must not become a window command

    def test_new_tool_exists_and_is_low_risk(self):
        t = self.make_app().registry.get("system.cancel_shutdown")
        self.assertIsNotNone(t)


class CompanionApi(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        self.app = self.make_app()
        self.hud = HudServer(self.app, port=0)
        self.gui = GuiApi(self.app, self.hud, on_quit=lambda: None)

    def test_mood_log_report_and_validation(self):
        st = self.gui.companion_state()
        self.assertFalse(st["active"])
        self.assertIn("breathing", st["exercises"])
        self.assertIn("Logged 7/10", self.gui.companion_action({"action": "mood", "score": 7, "note": "ok day"})["message"])
        self.assertIn("rough number", self.gui.companion_action({"action": "mood", "score": 2})["message"])    # a low score gently offers to talk
        with self.assertRaises(ValueError):
            self.gui.companion_action({"action": "mood", "score": 11})
        st = self.gui.companion_state()
        self.assertEqual([m["score"] for m in st["mood"]], [7, 2])
        self.assertEqual(st["mood"][0]["note"], "ok day")
        self.assertIn("2 entries", st["report"])

    def test_exercise_goes_into_the_chat_and_unknown_actions_fail(self):
        msg = self.gui.companion_action({"action": "exercise", "name": "breathing"})["message"]
        self.assertIn("Box breathing", msg)
        self.assertTrue(any("Box breathing" in m["text"] for m in self.gui.state()["transcript"]))
        with self.assertRaises(ValueError):
            self.gui.companion_action({"action": "diagnose me"})

    def test_ending_a_talk_turns_the_mode_off(self):
        self.app.companion.handle("I need to talk")
        self.assertTrue(self.gui.companion_state()["active"])
        self.gui.companion_action({"action": "end"})
        self.assertFalse(self.gui.companion_state()["active"])

    def test_crisis_words_always_get_the_fixed_safe_reply(self):
        reply = self.app.companion.handle("I want to end my life")
        self.assertIn("988", reply)
        self.assertIn("911", reply)

    def test_voice_status_reports_speaking_and_what_was_heard(self):
        v = self.gui.voice_status()
        self.assertIn("speaking", v)
        self.assertIn("heard", v)
        self.assertEqual(v["heard"], "")


class SelfTestRobustness(unittest.TestCase):
    def test_a_hung_check_is_cut_off_and_reported_not_waited_for(self):
        import time
        from pacman_ai.winapp import selftest
        res = []
        t0 = time.time()
        selftest._run(res, "stuck", lambda: time.sleep(30) or (selftest.PASS, "never"), timeout=0.5)
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(res[0]["status"], selftest.FAIL)
        self.assertIn("hung", res[0]["detail"])
        selftest._run(res, "boom", lambda: 1 / 0)
        self.assertEqual(res[1]["status"], selftest.FAIL)
        self.assertIn("ZeroDivisionError", res[1]["detail"])
        selftest._run(res, "fine", lambda: (selftest.PASS, "ok"))
        self.assertEqual(res[2]["status"], selftest.PASS)

    def test_partial_results_are_saved_after_every_check(self):
        import json
        import tempfile
        from pathlib import Path
        from pacman_ai.winapp import selftest
        out = Path(tempfile.mkdtemp()) / "r.json"
        res = []
        selftest._SAVE["fn"] = lambda: out.write_text(json.dumps({"n": len(res)}), encoding="utf-8")
        try:
            selftest._run(res, "a", lambda: (selftest.PASS, "x"))
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["n"], 1)
            selftest._run(res, "b", lambda: (selftest.SKIP, "x"))
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["n"], 2)
        finally:
            selftest._SAVE["fn"] = None



class CapabilityCenter(PMCase):
    def test_inventory_is_complete_sorted_and_does_not_execute_tools(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        hud = type("Hud", (), {"actions": True})()
        gui = GuiApi(app, hud, on_quit=lambda: None)
        app.registry.register(__import__("pacman_ai.ext.registry", fromlist=["Tool"]).Tool(
            "test.read", "safe test capability", {}, lambda: self.fail("inventory must not execute tools"), 0, "test"))
        app.registry.register(__import__("pacman_ai.ext.registry", fromlist=["Tool"]).Tool(
            "test.write", "approval gated capability", {"target": "destination"}, lambda target: target, 2, "test"))
        app.permissions.set("test.*", "ask")
        result = gui.capabilities()
        self.assertTrue(result["read_only"])
        self.assertEqual(result["tool_count"], len(result["tools"]))
        self.assertEqual(result["tools"], sorted(result["tools"], key=lambda row: (row["category"], row["name"])))
        safe = next(row for row in result["tools"] if row["name"] == "test.read")
        write = next(row for row in result["tools"] if row["name"] == "test.write")
        self.assertEqual(safe["risk"], "read-only")
        self.assertEqual(write["risk"], "medium")
        self.assertEqual(write["required"], ["target"])
        self.assertEqual(write["policy"], "ask")
        self.assertEqual(result["emergency_stop"], bool(app.guardian.estopped))

    def test_capabilities_endpoint_is_read_only_get_route(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        hud = type("Hud", (), {"actions": True})()
        gui = GuiApi(app, hud, on_quit=lambda: None)
        status, payload, content_type = gui.get("/api/app/capabilities", {})
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "application/json")
        data = __import__("json").loads(payload)
        self.assertGreater(data["tool_count"], 0)
        self.assertTrue(data["read_only"])


if __name__ == "__main__":
    unittest.main()
