"""Plugin manager. A plugin is a folder with plugin.json + plugin.py exposing register(api).

Security model (be aware): plugins are ordinary Python running inside Pakman with your privileges, so only
enable code you've read. To make that safer:
  * plugins are DISABLED until you enable them (`pacman-ai plugins enable <name>`)
  * enabling records a SHA-256 of the plugin's files; if any file changes later, the plugin refuses to load
    and a security alert is raised (so a tampered plugin can't silently run)
  * plugin tools go through the Guardian like everything else (default risk: medium = asks first)
  * a plugin can only read vault secrets in its own namespace (plugin.<name>.<key>)
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

from .. import paths
from .registry import Tool


def tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(d.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts:
            h.update(str(f.relative_to(d)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()


class PluginAPI:
    def __init__(self, manager: "PluginManager", name: str):
        self._m, self.name = manager, name

    def add_tool(self, name: str, description: str, params: dict | None, fn, risk: int = 2, untrusted: bool = False) -> None:
        full = f"{self.name}.{name}"
        self._m.registry.register(Tool(full, description, params or {}, fn, risk=max(1, min(int(risk), 3)),
                                       category=self.name, untrusted=untrusted))
        self._m.loaded.setdefault(self.name, []).append(full)

    def add_api_method(self, name: str, fn) -> None:
        if self._m.api_register:
            self._m.api_register(f"{self.name}.{name}", fn)

    def log(self, message: str) -> None:
        self._m.audit.log("plugin_log", plugin=self.name, message=str(message)[:300])

    def notify(self, title: str, message: str) -> None:
        if self._m.notify:
            self._m.notify(f"[{self.name}] {title}", message)

    def config(self, key: str, default=None):
        return self._m.cfg.get(f"plugins.{self.name}.{key}", default)

    def secret(self, key: str) -> str | None:
        return self._m.vault.get(f"plugin.{self.name}.{key}") if self._m.vault else None


class PluginManager:
    def __init__(self, cfg, registry, audit, vault=None, notify=None, api_register=None, alert=None):
        self.cfg, self.registry, self.audit, self.vault = cfg, registry, audit, vault
        self.notify, self.api_register, self.alert = notify, api_register, alert
        self.state_file = paths.file("plugins.json")
        self.dirs = [(paths.PROJECT_DIR / "plugins_builtin", True), (paths.sub("plugins"), False)]
        self.loaded: dict[str, list[str]] = {}
        self.errors: dict[str, str] = {}

    def _state(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, st: dict) -> None:
        self.state_file.write_text(json.dumps(st, indent=2), encoding="utf-8")

    def discover(self) -> list[dict]:
        st, out, seen = self._state(), [], set()
        for base, builtin in self.dirs:
            if not base.is_dir():
                continue
            for d in sorted(p for p in base.iterdir() if p.is_dir() and (p / "plugin.json").exists()):
                try:
                    man = json.loads((d / "plugin.json").read_text(encoding="utf-8"))
                except ValueError:
                    continue
                name = man.get("name", d.name)
                if name in seen:
                    continue
                seen.add(name)
                s = st.get(name, {})
                cur = tree_hash(d)
                out.append({"name": name, "dir": d, "manifest": man, "builtin": builtin, "enabled": bool(s.get("enabled")),
                            "hash_ok": (not s.get("enabled")) or s.get("hash") == cur, "loaded": name in self.loaded,
                            "error": self.errors.get(name, "")})
        return out

    def _find(self, name: str) -> dict:
        for p in self.discover():
            if p["name"] == name:
                return p
        raise KeyError(f"no plugin named '{name}'")

    def load(self, p: dict) -> None:
        name = p["name"]
        entry = p["dir"] / p["manifest"].get("entry", "plugin.py")
        spec = importlib.util.spec_from_file_location(f"pacman_plugin_{name}", entry)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "register"):
            raise RuntimeError("plugin has no register(api) function")
        mod.register(PluginAPI(self, name))
        self.audit.log("plugin_loaded", name=name, tools=self.loaded.get(name, []))

    def load_enabled(self) -> list[str]:
        loaded = []
        for p in self.discover():
            if not p["enabled"] or p["name"] in self.loaded:
                continue
            if not p["hash_ok"]:
                msg = f"plugin '{p['name']}' changed since you enabled it - NOT loaded. Review it, then re-enable."
                self.errors[p["name"]] = "modified since enabled"
                self.audit.log("plugin_tampered", name=p["name"])
                if self.alert:
                    self.alert("high", "plugins", msg, f"plugin:{p['name']}")
                continue
            try:
                self.load(p)
                loaded.append(p["name"])
            except Exception as e:  # noqa: BLE001 - a broken plugin must not stop Pakman starting
                self.errors[p["name"]] = f"{type(e).__name__}: {e}"
                self.registry.unregister_prefix(p["name"] + ".")
                self.audit.log("plugin_error", name=p["name"], error=self.errors[p["name"]])
        return loaded

    def enable(self, name: str) -> str:
        p = self._find(name)
        st = self._state()
        st[name] = {"enabled": True, "hash": tree_hash(p["dir"])}
        self._save(st)
        self.errors.pop(name, None)
        self.audit.log("plugin_enabled", name=name)
        self.loaded.pop(name, None)
        self.registry.unregister_prefix(name + ".")
        self.load_enabled()
        if name in self.errors:
            return f"enabled but failed to load: {self.errors[name]}"
        return f"plugin '{name}' enabled ({len(self.loaded.get(name, []))} tool(s))"

    def disable(self, name: str) -> str:
        st = self._state()
        st.setdefault(name, {})["enabled"] = False
        self._save(st)
        self.registry.unregister_prefix(name + ".")
        self.loaded.pop(name, None)
        self.audit.log("plugin_disabled", name=name)
        return f"plugin '{name}' disabled"

    def describe(self) -> str:
        rows = self.discover()
        if not rows:
            return "No plugins installed."
        lines = []
        for p in rows:
            state = "ENABLED" if p["enabled"] and p["loaded"] else ("TAMPERED" if not p["hash_ok"] else ("error" if p["error"] else "disabled"))
            lines.append(f"{p['name']:14} {state:9} {'(built-in) ' if p['builtin'] else ''}{p['manifest'].get('description', '')}"
                         + (f"  [{p['error']}]" if p["error"] else ""))
        return "\n".join(lines)
