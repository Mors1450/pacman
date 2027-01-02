import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from pacman_ai.core.actions import ActionSpec, VerifySpec
from pacman_ai.core.missionrt import MissionRuntime
from pacman_ai.core import specialists as SP


class MissionVerificationScopeTests(unittest.TestCase):
    def setUp(self):
        self.runtime = object.__new__(MissionRuntime)
        self.runtime.now = __import__("time").time
        self.runtime.registry = Mock()
        self.runtime.registry.get.return_value = SimpleNamespace(risk=0)
        self.runtime.registry.call.return_value = SimpleNamespace(ok=True, output="ok: verified")

    def test_verification_tool_must_be_in_read_only_verifier_allowlist(self):
        scope = SP.Scope(SP.get("windows_operator"))
        spec = ActionSpec(tool="system.info", verify=VerifySpec(kind="tool", tool="vault.get"))

        result = self.runtime.verify(spec, "action completed", scope=scope)

        self.assertEqual(result.status, "unverified")
        self.assertIn("outside", result.evidence)
        self.runtime.registry.call.assert_not_called()

    def test_verification_tool_runs_under_narrow_verifier_scope(self):
        scope = SP.Scope(SP.get("windows_operator"))
        spec = ActionSpec(tool="system.info", verify=VerifySpec(kind="tool", tool="fs.read", args={"path": "C:/safe/a.txt"}, expect="verified"))

        result = self.runtime.verify(spec, "action completed", scope=scope)

        self.assertEqual(result.status, "passed")
        ctx = self.runtime.registry.call.call_args.args[2]
        self.assertEqual(ctx.scope.specialist.id, "verification_agent")

    def test_empty_tool_scope_denies_every_tool(self):
        scope = SP.Scope(SP.get("windows_operator"), tools=())

        self.assertIn("outside", scope.admit("system.info", {}))

    def test_none_tool_scope_keeps_specialist_default_allowlist(self):
        scope = SP.Scope(SP.get("windows_operator"), tools=None)

        self.assertEqual(scope.admit("system.info", {}), "")

    def test_verifier_cannot_escape_mission_tool_allowlist(self):
        scope = SP.Scope(SP.get("windows_operator"), tools=("system.info",))
        spec = ActionSpec(tool="system.info", verify=VerifySpec(kind="tool", tool="fs.read", args={"path": "C:/safe/a.txt"}))

        result = self.runtime.verify(spec, "action completed", scope=scope)

        self.assertEqual(result.status, "unverified")
        self.assertIn("outside", result.evidence)
        self.runtime.registry.call.assert_not_called()

    def test_file_verification_cannot_escape_mission_path_scope(self):
        scope = SP.Scope(SP.get("software_engineer"), paths=("/safe/workspace",))
        spec = ActionSpec(tool="fs.write", verify=VerifySpec(kind="file_exists", path="/outside/secret.txt"))

        result = self.runtime.verify(spec, "action completed", scope=scope)

        self.assertEqual(result.status, "unverified")
        self.assertIn("outside", result.evidence)
        self.runtime.registry.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
