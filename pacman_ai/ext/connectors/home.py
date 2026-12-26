"""Home Assistant as a connector: the existing integration (ext/homeassistant.py, local network, long-lived token in the vault) shown
in the connector list with a real health check, history and scoped permissions:

  devices.read       list devices and their state
  devices.control    lights, switches, fans, media players, scenes, thermostats (thermostats ask first)
  devices.security   locks, garage doors/covers, alarm panels, sirens: OFF unless you grant it; every single use still asks (HIGH risk)

Per-entity scope: connector.home_scope allow=light.* block=switch.heater* limits which devices can be controlled at all."""
from __future__ import annotations

from .base import Connector, ConnectorError, Scope


class Home(Connector):
    id, title, kind = "home", "Home Assistant (smart home)", "home"
    hosts = ()
    vault_keys = ("home_assistant_token",)
    scopes = (
        Scope("devices.read", "list smart-home devices and their state"),
        Scope("devices.control", "turn lights/switches/fans/media on and off, scenes, thermostats", write=True),
        Scope("devices.security", "locks, garage doors, alarms and sirens (every use asks you, HIGH risk)", write=True),
    )
    default_grants = ("devices.read", "devices.control")       # what the existing integration always allowed; security stays off
    setup_help = "Set home.url (e.g. http://homeassistant.local:8123) and save a long-lived access token in Settings > Vault as home_assistant_token."

    def __init__(self, manager):
        super().__init__(manager)
        self.home = manager.home

    def configured(self) -> bool:
        return self.home is not None and self.home.configured()

    def check(self) -> str:
        from ..homeassistant import HomeError
        try:
            return self.home.health()
        except HomeError as e:
            kind = "auth" if "401" in str(e) or "rejected the token" in str(e) else "network"
            raise ConnectorError(str(e), kind) from None

    def on_scope_change(self, scope: str, granted: bool) -> None:
        if scope == "devices.security":                         # one switch, not two: the old setting follows the grant
            self.cfg.set("home.allow_sensitive", bool(granted))

    def set_scope(self, allow: str = "", block: str = "") -> str:
        def pats(v):
            out = [p.strip().lower() for p in str(v).replace(";", ",").split(",") if p.strip()]
            for p in out:
                if not all(ch.isalnum() or ch in "._*?" for ch in p) or "." not in p:
                    raise ConnectorError(f"'{p}' isn't an entity pattern like light.* or switch.kitchen", "invalid")
            return out
        if allow != "":
            self.cfg.set("home.entities", [] if allow.strip().lower() in ("all", "*", "none") else pats(allow))
        if block != "":
            self.cfg.set("home.blocked_entities", [] if block.strip().lower() == "none" else pats(block))
        a, b = self.cfg.get("home.entities", []) or [], self.cfg.get("home.blocked_entities", []) or []
        self.m.record(self.id, "scope", f"allow={','.join(a) or 'all'} block={','.join(b) or 'none'}", True)
        return f"Smart home scope: may control {', '.join(a) or 'any allowed device type'}; never {', '.join(b) or '(nothing blocked)'}."
