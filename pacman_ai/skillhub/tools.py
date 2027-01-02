"""Assistant tools for the skill registry and the MCP client. Registered from tools.register_all (kept here so the big catalogue
file only gets one line). Managing skills/MCP is never something a skill itself may do (manifest.FORBIDDEN)."""
from __future__ import annotations

from ..ext.registry import Tool

SRC = "a folder, .zip, SKILL.md path, github:owner/repo@<40-char commit>[/folder], or git+https://...@<commit>#folder"


def register(app) -> None:
    hub, mcp = app.skillhub, app.mcp

    def T(name, desc, params, fn, risk=1, untrusted=False):
        app.registry.register(Tool(name, desc, params, fn, risk, name.split(".")[0], untrusted))

    def _install(source, hash):
        return hub.install(source, hash)

    T("skills.list", "List installed skills (instructions, workflows and sandboxed code) with version, state and source trust", {},
      lambda: hub.describe(), 0)
    T("skills.find", "Find installed skills that fit a request (only the matches, with how to run them)", {"query": "what the user wants"},
      lambda query: hub.find(query), 0, untrusted=True)
    T("skills.show", "Show one skill: manifest, permissions, steps, source, hash and earlier versions", {"name": "skill name"},
      lambda name: hub.show(name), 0, untrusted=True)
    T("skills.inspect", "Review a skill BEFORE installing: files, permissions (and the real tools they reach), warnings, provenance and its content hash. Installs nothing",
      {"source": SRC}, lambda source: hub.review_text(hub.inspect(source)), 1, untrusted=True)
    T("skills.install", "Install (or update) a skill exactly as reviewed: needs the content hash from skills.inspect. Always asks",
      {"source": SRC, "hash": "the 64-character content hash shown by skills.inspect"}, _install,
      lambda a: (3, f"install the skill from {str(a.get('source', ''))[:120]} (sha256 {str(a.get('hash', ''))[:12]}...)"), untrusted=True)
    T("skills.create", "Save a reusable workflow skill made of existing Pakman tools, with {{param}} placeholders. Its permissions are exactly the tools it uses",
      {"name": "short name", "description": "what it does", "steps": "JSON list: [{\"tool\": \"system.volume\", \"args\": {\"action\": \"set\", \"level\": \"{{level}}\"}}]",
       "params?": "JSON object: {\"level\": {\"type\": \"integer\", \"default\": 20}}", "examples?": "example requests separated by ;"},
      lambda name, description, steps, params="", examples="": hub.create_workflow(name, description, steps, params, examples=examples), 2)
    T("skills.run", "Run an installed skill. Workflows run their declared steps (each checked by the Guardian); code skills run in the Windows sandbox and ask first",
      {"name": "skill name", "params?": "JSON object of the skill's parameters"},
      lambda name, params="": hub.run(name, params), hub.risk, hub.untrusted_output)
    T("skills.test", "Run a skill's own test cases (workflows are checked as plans; code runs in the sandbox)", {"name": "skill name"},
      lambda name: hub.test(name), lambda a: (3, f"runs the tests of skill '{a.get('name', '')}', which may execute its code in the sandbox")
      if (hub._row(str(a.get("name", ""))) or {}).get("kind") == "code" else (0, "checks a skill's plan"), untrusted=True)
    T("skills.validate", "Validate a skill folder/source or an installed skill: manifest, permissions, files and integrity", {"target": "installed skill name, or a source"},
      lambda target: hub.validate(target), 1, untrusted=True)
    T("skills.enable", "Turn an installed skill back on (re-checks its files first)", {"name": "skill name"}, lambda name: hub.set_enabled(name, True), 2)
    T("skills.disable", "Turn an installed skill off without deleting it", {"name": "skill name"}, lambda name: hub.set_enabled(name, False), 1)
    T("skills.rollback", "Go back to the previous installed version of a skill", {"name": "skill name"}, lambda name: hub.rollback(name), 2)
    T("skills.uninstall", "Uninstall a skill and delete its files", {"name": "skill name"}, lambda name: hub.uninstall(name),
      lambda a: (2, f"uninstall skill '{a.get('name', '')}'"))

    T("mcp.servers", "List your MCP servers, whether each is approved/running, and its tools with their policies", {},
      lambda: "\n\n".join(mcp.show(s["name"]) for s in mcp.servers()) or "No MCP servers. Add one with mcp.add (it stays off until you approve it).", 0)
    T("mcp.add", "Add an MCP server (stdio). It is NOT started until you approve it with mcp.approve",
      {"name": "short name", "command": "program, e.g. npx, uvx, node or a full .exe path", "args?": "JSON list of arguments",
       "env?": "JSON object; secrets as \"vault:<secret name>\"", "cwd?": "working folder", "timeout?": "seconds per request (max 300)"},
      lambda name, command, args="", env="", cwd="", timeout=30: mcp.add(name, command, args, env, cwd, timeout),
      lambda a: (2, f"add MCP server '{a.get('name', '')}': {str(a.get('command', ''))[:80]} {str(a.get('args', ''))[:120]}"))
    T("mcp.approve", "Approve an MCP server so Pakman may start it (bound to its exact program file and launch settings)", {"name": "server name"},
      lambda name: mcp.approve(name), lambda a: (3, "approve starting this MCP server program:\n" + _safe_show(mcp, a.get("name", ""))))
    T("mcp.revoke", "Revoke an MCP server: stop it now and require approval again", {"name": "server name"}, lambda name: mcp.revoke(name), 1)
    T("mcp.disable", "Disable an MCP server (stops it)", {"name": "server name"}, lambda name: mcp.set_enabled(name, False), 1)
    T("mcp.enable", "Enable a disabled MCP server", {"name": "server name"}, lambda name: mcp.set_enabled(name, True), 2)
    T("mcp.remove", "Remove an MCP server and its tool policies", {"name": "server name"}, lambda name: mcp.remove(name), 2)
    T("mcp.tools", "Start an approved MCP server if needed and list its tools (server text is untrusted data)", {"server": "server name"},
      lambda server: mcp.list_text(server), lambda a: (1, f"start/contact MCP server '{a.get('server', '')}'"), untrusted=True)
    T("mcp.call", "Call a tool on an approved MCP server; arguments are checked against the tool's schema. Asks unless you allowed that tool",
      {"server": "server name", "tool": "tool name", "arguments?": "JSON object"},
      lambda server, tool, arguments="{}": mcp.call(server, tool, arguments), mcp.risk, untrusted=True)
    T("mcp.policy", "Set one MCP tool's policy: ask, allow (bound to its current description/schema) or deny", {"server": "server name", "tool": "tool name", "policy": "ask|allow|deny"},
      lambda server, tool, policy: mcp.set_policy(server, tool, policy),
      lambda a: (3, f"let MCP tool {a.get('server', '')}/{a.get('tool', '')} run without asking") if a.get("policy") == "allow" else (1, "tighten an MCP tool policy"))


def _safe_show(mcp, name) -> str:
    try:
        return mcp.show(name)
    except Exception as e:  # noqa: BLE001 - the approval text must still render
        return f"{name}: {e}"
