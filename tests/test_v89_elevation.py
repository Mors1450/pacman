"""Administrator actions: Pakman asks, then Windows' own UAC prompt, a fixed validated script, a checked result, an audit row.
The UAC launcher is faked on non-Windows runs (labelled mock); the real ShellExecuteEx 'runas' path runs on the Windows CI machine."""
import json
import os
import re
import unittest

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext
from pacman_ai.winapp import elevate


class FakeUAC:
    """Mock of ShellExecuteEx 'runas': records the request, then plays the user's answer."""
    def __init__(self, answer="yes", result=None):
        self.answer, self.result, self.calls = answer, result or {"ok": True}, []

    def __call__(self, exe, params, timeout):
        self.calls.append((exe, params, timeout))
        if self.answer == "no":
            return "declined", 1223
        import base64
        script = base64.b64decode(params.split("-EncodedCommand ")[1]).decode("utf-16-le")
        path = re.search(r"Set-Content -Path '([^']+)'", script).group(1)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.result, f)
        return "ok", 0


class Elevation(PMCase):
    def test_only_fixed_actions_with_validated_arguments(self):
        s = elevate.build_script("service_restart", {"name": "Spooler"}, "C:/t/r.json")
        self.assertIn("Restart-Service -Name 'Spooler'", s)
        for bad in ("Spooler; Remove-Item C:\\ -Recurse", "x' ; calc ; '", "$(evil)"):
            with self.assertRaises(ValueError):
                elevate.build_script("service_restart", {"name": bad}, "r.json")
        with self.assertRaises(ValueError):
            elevate.build_script("run_anything", {"cmd": "format c:"}, "r.json")
        with self.assertRaises(ValueError):
            elevate.build_script("check", {"extra": "x"}, "r.json")
        with self.assertRaises(ValueError):
            elevate.build_script("block_site", {"domain": "not a domain"}, "r.json")

    def test_yes_runs_and_reports_the_checked_result(self):
        app = self.make_app()
        uac = FakeUAC(result={"ok": True, "status": "Running"})
        b = elevate.ElevationBroker(app.audit, runner=uac)
        res = b.run("service_restart", {"name": "Spooler"})
        self.assertTrue(res["ok"])
        self.assertEqual(uac.calls[0][0], "powershell.exe")
        self.assertIn("-EncodedCommand", uac.calls[0][1])
        self.assertEqual(b.say(res), "Done - the service is now Running.")
        self.assertTrue(any("admin_action" in json.dumps(r) for r in app.audit.tail(5)))

    def test_no_on_the_windows_prompt_changes_nothing(self):
        app = self.make_app()
        b = elevate.ElevationBroker(app.audit, runner=FakeUAC("no"))
        res = b.run("adapter_disable", {"name": "Wi-Fi"})
        self.assertFalse(res["ok"])
        self.assertIn("you said No", b.say(res))

    def test_tools_always_ask_inside_pakman_first(self):
        app = self.make_app()
        for name in ("admin.check", "admin.service", "admin.adapter", "admin.repair_files", "admin.block_site"):
            self.assertEqual(app.registry.get(name).risk, 3, name)

        class No(AlwaysYes):
            def request(self, req):
                self.requests.append(req)
                return False
        uac = FakeUAC()
        from unittest import mock
        no = No()
        with mock.patch.object(elevate, "_shell_execute_runas", uac):
            r = app.registry.call("admin.check", {}, CallContext(approver=no))
        self.assertFalse(r.ok)
        self.assertEqual(len(no.requests), 1)                                  # Pakman asked...
        self.assertEqual(uac.calls, [])                                        # ...you said no, so Windows was never asked


@unittest.skipUnless(os.name == "nt", "the real UAC path (ShellExecuteEx runas) exists only on Windows")
class RealWindowsElevation(PMCase):
    def test_check_runs_elevated_on_the_windows_ci_machine(self):
        app = self.make_app()
        res = elevate.ElevationBroker(app.audit).run("check")
        print("\nadmin check:", res)
        self.assertTrue(res["ok"], res)                                        # CI runners allow elevation without a prompt
        self.assertTrue(res.get("admin"), res)
