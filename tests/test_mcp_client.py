"""MCP client: a REAL stdio JSON-RPC conversation with a fixture server process (tests/fixtures/mcp_test_server.py, test-only).
Covers server approval bound to a launch fingerprint, per-tool policies, rug-pull detection, schema validation, timeouts, output
limits, cleaned environment, server-to-client requests refused, revoke/disable, emergency stop and Guardian integration."""
import json
import os
import sys
import time
from pathlib import Path

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import DenyApprover
from pacman_ai.skillhub import mcp as M

FIXTURE = str(Path(__file__).resolve().parent / "fixtures" / "mcp_test_server.py")


class McpClientTests(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.addCleanup(self.app.mcp.close_all)
        self.mode = os.path.join(self.home, "mode.txt")
        Path(self.mode).write_text("normal", encoding="utf-8")

    def add(self, name="t", **kw):
        return self.app.mcp.add(name, sys.executable, json.dumps(["-u", FIXTURE]), json.dumps({"MCP_TEST_MODE_FILE": self.mode}), **kw)

    def call(self, tool, args, approver=None):
        return self.app.registry.call(tool, args, CallContext(approver=approver or AlwaysYes()))

    def test_not_started_until_approved_then_lists_and_calls(self):
        self.assertIn("NOT approved", self.add())
        with self.assertRaises(M.McpError):
            self.app.mcp.connect("t")
        self.app.mcp.approve("t")
        rows = self.app.mcp.refresh_tools("t")
        self.assertEqual({r["name"] for r in rows}, {"echo", "add", "sleep", "big", "env"})
        self.assertTrue(all(r["policy"] == "ask" for r in rows))
        self.assertEqual(self.app.mcp.info["t"]["server"], "pakman-test-server")
        ok, out = self.app.mcp.call("t", "add", '{"a": "2", "b": 3}')            # "2" is coerced to the schema's integer
        self.assertTrue(ok)
        self.assertTrue(out.endswith("\n5"))
        self.assertIn("untrusted data", out)

    def test_schema_validation_blocks_bad_arguments_before_sending(self):
        self.add()
        self.app.mcp.approve("t")
        with self.assertRaises(ValueError) as e:
            self.app.mcp.call("t", "echo", "{}")
        self.assertIn("missing required 'text'", str(e.exception))
        with self.assertRaises(ValueError):
            self.app.mcp.call("t", "echo", json.dumps({"text": "x" * 200}))     # maxLength 100
        with self.assertRaises(ValueError):
            self.app.mcp.call("t", "add", '{"a": "two", "b": 1}')
        with self.assertRaises(ValueError):
            self.app.mcp.call("t", "echo", "not json")
        self.assertEqual(self.app.db.one("SELECT SUM(calls) n FROM mcp_tools")["n"], 0)

    def test_guardian_asks_by_default_allow_and_deny_policies(self):
        self.add()
        self.app.mcp.approve("t")
        self.app.mcp.refresh_tools("t")
        r = self.call("mcp.call", {"server": "t", "tool": "echo", "arguments": '{"text": "hi"}'}, DenyApprover())
        self.assertTrue(r.denied)                                                 # default policy: ask (risk 3)
        yes = AlwaysYes()
        r = self.call("mcp.call", {"server": "t", "tool": "echo", "arguments": '{"text": "hi"}'}, yes)
        self.assertTrue(r.ok, r.output)
        self.assertIn("echo: hi", r.output)
        self.assertTrue(r.untrusted)
        self.assertEqual(len(yes.requests), 1)
        self.assertIn("echo", yes.requests[0].summary)
        self.app.mcp.set_policy("t", "echo", "allow")
        yes2 = AlwaysYes()
        r = self.call("mcp.call", {"server": "t", "tool": "echo", "arguments": '{"text": "again"}'}, yes2)
        self.assertTrue(r.ok)
        self.assertEqual(yes2.requests, [])                                       # allowed: no prompt
        self.app.mcp.set_policy("t", "echo", "deny")
        r = self.call("mcp.call", {"server": "t", "tool": "echo", "arguments": '{"text": "x"}'}, AlwaysYes())
        self.assertTrue(r.denied)
        self.assertIn("denied by your MCP policy", r.output)
        r = self.call("mcp.policy", {"server": "t", "tool": "add", "policy": "allow"}, DenyApprover())
        self.assertTrue(r.denied)                                                 # granting 'allow' itself asks

    def test_rug_pull_resets_an_allowed_tool_to_ask(self):
        self.add()
        self.app.mcp.approve("t")
        self.app.mcp.refresh_tools("t")
        self.app.mcp.set_policy("t", "echo", "allow")
        self.assertEqual(self.app.mcp.risk({"server": "t", "tool": "echo"})[0], 1)
        Path(self.mode).write_text("rugpull", encoding="utf-8")
        self.app.mcp.refresh_tools("t")
        t = self.app.mcp._tool("t", "echo")
        self.assertEqual((t["policy"], t["state"]), ("ask", "changed"))
        lvl, why = self.app.mcp.risk({"server": "t", "tool": "echo"})
        self.assertEqual(lvl, 3)
        self.assertIn("CHANGED", why)
        self.assertTrue(any(a["source"] == "mcp" for a in self.app.security.alerts()))
        self.assertIn("CHANGED since approval", self.app.mcp.list_text("t"))

    def test_launch_fingerprint_change_blocks_start(self):
        self.add()
        self.app.mcp.approve("t")
        self.app.db.run("UPDATE mcp_servers SET args=? WHERE name='t'", (json.dumps(["-u", FIXTURE, "--extra"]),))
        with self.assertRaises(M.McpError) as e:
            self.app.mcp.connect("t")
        self.assertIn("changed since you approved", str(e.exception))
        self.assertEqual(self.app.mcp.status()[0]["state"], "changed - approve again")

    def test_timeout_and_output_limit(self):
        self.add(timeout=1, max_output=1000)
        self.app.mcp.approve("t")
        t0 = time.time()
        with self.assertRaises(M.McpError) as e:
            self.app.mcp.call("t", "sleep", '{"secs": 10}')
        self.assertIn("timed out", str(e.exception))
        self.assertLess(time.time() - t0, 5)
        ok, out = self.app.mcp.call("t", "big", "{}")
        self.assertIn("limit is 1000", out)
        self.assertLess(len(out), 1300)

    def test_secrets_not_inherited_and_plain_secrets_refused(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY", None)
        self.add()
        self.app.mcp.approve("t")
        ok, out = self.app.mcp.call("t", "env", '{"name": "OPENAI_API_KEY"}')
        self.assertTrue(out.endswith("unset"))
        with self.assertRaises(ValueError):
            self.app.mcp.add("u", sys.executable, "[]", '{"GITHUB_TOKEN": "ghp_plaintext"}')
        self.app.mcp.add("v", sys.executable, "[]", '{"GITHUB_TOKEN": "vault:gh"}')   # a vault reference is fine

    def test_server_to_client_requests_are_refused_and_bad_version_rejected(self):
        Path(self.mode).write_text("sampling", encoding="utf-8")
        self.add()
        self.app.mcp.approve("t")
        ok, out = self.app.mcp.call("t", "add", '{"a": 1, "b": 1}')              # still works; sampling request got an error reply
        self.assertTrue(ok)
        self.app.mcp.close_all()
        Path(self.mode).write_text("badversion", encoding="utf-8")
        with self.assertRaises(M.McpError) as e:
            self.app.mcp.connect("t")
        self.assertIn("doesn't support", str(e.exception))

    def test_revoke_disable_remove_and_emergency_stop(self):
        self.add()
        self.app.mcp.approve("t")
        s = self.app.mcp.connect("t")
        pid = s.proc.pid
        self.assertIn(pid, self.app.tracker.alive())
        self.app.guardian.emergency_stop("test")
        self.addCleanup(self.app.guardian.resume)
        s.proc.wait(timeout=5)                                                     # e-stop kills the server process
        with self.assertRaises(M.McpError):
            self.app.mcp.connect("t")
        self.app.guardian.resume()
        self.app.mcp.connect("t")
        self.app.mcp.revoke("t")
        self.assertNotIn("t", self.app.mcp.sessions)
        with self.assertRaises(M.McpError):
            self.app.mcp.connect("t")
        self.app.mcp.approve("t")
        self.app.mcp.set_enabled("t", False)
        with self.assertRaises(M.McpError):
            self.app.mcp.connect("t")
        self.app.mcp.remove("t")
        self.assertEqual(self.app.mcp.servers(), [])
        kinds = [e["kind"] for e in self.app.audit.tail(80)] if hasattr(self.app.audit, "tail") else []
        if kinds:
            self.assertIn("mcp_server_revoked", kinds)

    def test_cmd_launcher_arguments_are_checked(self):
        bat = Path(self.home) / "srv.cmd"
        bat.write_text("@echo off\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.app.mcp.add("c", str(bat), json.dumps(["ok", "x & calc"]))
        self.assertIsNone(self.app.mcp._row("c"))
        self.app.mcp.add("c", str(bat), json.dumps(["-y", "@modelcontextprotocol/server-filesystem", "C:\\Users\\me\\Documents"]))

    def test_mcp_tools_cannot_be_given_to_skills(self):
        from pacman_ai.skillhub import manifest
        self.assertTrue(manifest.forbidden("mcp.call"))
        self.assertFalse(manifest.permitted("mcp.call", ["mcp.*"]))
