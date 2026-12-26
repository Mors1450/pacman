"""Integration framework: connect Pakman to other services without writing code.

Configure in config.json (Pakman's data folder) under "integrations", for example:
  "discord":  {"type": "webhook", "url": "{vault:discord_webhook}"}
  "home":     {"type": "rest", "base_url": "http://192.168.1.20:8123/api", "allow_private": true,
               "headers": {"Authorization": "Bearer {vault:ha_token}"}}
  "deploy":   {"type": "shell", "commands": {"staging": "cd ~/site && ./deploy.sh staging"}}
Secrets use {vault:NAME} placeholders, resolved only at call time - the model never sees them.
"""
from __future__ import annotations

import json
import re
import shlex
import urllib.error
import urllib.parse
import urllib.request

from ..computer import web


class IntegrationError(Exception):
    pass


def _resolve(value, vault):
    if isinstance(value, str):
        def sub(m):
            secret = vault.get(m.group(1)) if vault else None
            if secret is None:
                raise IntegrationError(f"vault secret '{m.group(1)}' not found (is the vault unlocked?)")
            return secret
        return re.sub(r"\{vault:([A-Za-z0-9_.\-]+)\}", sub, value)
    if isinstance(value, dict):
        return {k: _resolve(v, vault) for k, v in value.items()}
    return value


def _http(method: str, url: str, headers: dict, body: bytes | None, allow_private: bool, timeout: float = 20) -> tuple[int, str]:
    web.check_url(url, allow_private)
    req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": web.UA, **headers})
    opener = urllib.request.build_opener(web._Redirect) if not allow_private else urllib.request.build_opener()
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read(500_000).decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(2000).decode(errors="replace")
    except (urllib.error.URLError, OSError) as e:
        raise IntegrationError(f"request failed: {e}") from e


class IntegrationManager:
    def __init__(self, cfg, vault, terminal=None, guardian=None):
        self.cfg, self.vault, self.terminal, self.guardian = cfg, vault, terminal, guardian

    def configs(self) -> dict:
        return self.cfg.section("integrations")

    def list(self) -> str:
        cs = self.configs()
        if not cs:
            return "No integrations configured. Add them under \"integrations\" in config.json in Pakman's data folder (see docs)."
        lines = []
        for name, c in cs.items():
            extra = ", ".join(c.get("commands", {})) if c.get("type") == "shell" else (c.get("base_url") or "webhook")
            lines.append(f"{name:14} {c.get('type', '?'):8} {extra[:60]}")
        return "\n".join(lines)

    def risk(self, args: dict) -> tuple[int, str]:
        c = self.configs().get(args.get("name", ""))
        if not c:
            return 1, "unknown integration"
        t = c.get("type")
        if t == "shell":
            cmd = c.get("commands", {}).get(args.get("action", ""), "")
            return (self.guardian.command_risk(cmd) if self.guardian else (3, "shell integration"))
        if t == "webhook":
            return 2, "sends data to an external webhook"
        method = str(args.get("method", "GET")).upper()
        return (1, "REST read") if method == "GET" else (2, f"REST {method} changes data on an external service")

    def call(self, name: str, action: str = "", method: str = "GET", path: str = "", data: str = "", args: str = "") -> tuple[bool, str]:
        c = self.configs().get(name)
        if not c:
            raise IntegrationError(f"no integration named '{name}'")
        t = c.get("type")
        if t == "webhook":
            url = _resolve(c["url"], self.vault)
            payload = {"content": data or action} if "discord" in url else {"text": data or action}
            status, body = _http("POST", url, {"Content-Type": "application/json"}, json.dumps(payload).encode(), c.get("allow_private", False))
            return status < 400, f"HTTP {status} {body[:300]}"
        if t == "rest":
            base = _resolve(c["base_url"], self.vault).rstrip("/")
            url = base + "/" + path.lstrip("/")
            headers = _resolve(c.get("headers", {}), self.vault)
            body = data.encode() if data else None
            if body:
                headers.setdefault("Content-Type", "application/json")
            status, text = _http(method.upper(), url, headers, body, c.get("allow_private", False))
            return status < 400, f"HTTP {status}\n{text[:4000]}"
        if t == "shell":
            tmpl = c.get("commands", {}).get(action)
            if not tmpl:
                raise IntegrationError(f"integration '{name}' has no command '{action}' (available: {', '.join(c.get('commands', {}))})")
            cmd = tmpl.replace("{args}", " ".join(shlex.quote(a) for a in shlex.split(args)) if args else "")
            if not self.terminal:
                raise IntegrationError("terminal unavailable")
            return self.terminal.run(cmd, timeout=120)
        raise IntegrationError(f"unknown integration type '{t}'")
