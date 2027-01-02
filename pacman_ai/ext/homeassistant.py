"""Smart home through Home Assistant's REST API (works with lights, switches, thermostats, TVs, scenes and most other devices
Home Assistant supports). Local network only; your Home Assistant URL and a long-lived access token (kept in the vault or the
PACMAN_HA_TOKEN environment variable) are all it needs.

Safety design:
 * only these device types are controllable by default: light, switch, fan, climate, media_player, scene, input_boolean
 * SENSITIVE types (lock, cover = garage doors/blinds, alarm_control_panel, siren) are blocked unless `home.allow_sensitive` is true,
   and even then every use is HIGH risk, so it ALWAYS asks you first
 * `script`, `automation`, `shell_command`, `homeassistant.*` (restart etc.) and any service not on the allowlist are never called
 * redirects are never followed; the token is only ever sent to the configured URL; device names from Home Assistant are treated
   as untrusted text"""
from __future__ import annotations

import difflib
import fnmatch
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from ..util import register_secret, short

SAFE_DOMAINS = ("light", "switch", "fan", "climate", "media_player", "scene", "input_boolean")
SENSITIVE_DOMAINS = ("lock", "cover", "alarm_control_panel", "siren")
READ_DOMAINS = SAFE_DOMAINS + SENSITIVE_DOMAINS + ("sensor", "binary_sensor", "weather", "person")
SERVICES = {
    "light": {"turn_on", "turn_off", "toggle"}, "switch": {"turn_on", "turn_off", "toggle"},
    "fan": {"turn_on", "turn_off", "toggle", "set_percentage"}, "input_boolean": {"turn_on", "turn_off", "toggle"},
    "climate": {"set_temperature", "set_hvac_mode", "turn_on", "turn_off"}, "scene": {"turn_on"},
    "media_player": {"turn_on", "turn_off", "media_play", "media_pause", "media_stop", "media_next_track", "media_previous_track",
                     "volume_set", "volume_up", "volume_down", "volume_mute"},
    "lock": {"lock", "unlock"}, "cover": {"open_cover", "close_cover", "stop_cover", "set_cover_position"},
    "alarm_control_panel": {"alarm_arm_home", "alarm_arm_away", "alarm_disarm"}, "siren": {"turn_on", "turn_off"},
}
# extra data fields a caller may pass (everything else is dropped)
DATA_KEYS = {"brightness_pct", "color_temp_kelvin", "rgb_color", "temperature", "hvac_mode", "volume_level", "percentage",
             "position", "is_volume_muted"}
ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


class HomeError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def service_risk(domain: str) -> int:
    return 3 if domain in SENSITIVE_DOMAINS else 2 if domain == "climate" else 1


class HomeAssistant:
    def __init__(self, cfg, vault=None):
        self.cfg, self.vault = cfg, vault
        self._opener = urllib.request.build_opener(_NoRedirect)

    # ---- config
    def _token(self) -> str:
        tok = os.environ.get("PACMAN_HA_TOKEN", "")
        if not tok and self.vault is not None:
            try:
                tok = self.vault.get("home_assistant_token") or ""
            except Exception:  # noqa: BLE001
                tok = ""
        if tok:
            register_secret(tok)
        return tok.strip()

    def base(self) -> str:
        url = (self.cfg.get("home.url") or "").strip().rstrip("/")
        if url and urllib.parse.urlparse(url).scheme not in ("http", "https"):
            raise HomeError("home.url must start with http:// or https://")
        return url

    def configured(self) -> bool:
        try:
            return bool(self.base() and self._token())
        except HomeError:
            return False

    # ---- scoped entity permissions (connectors.home / home.entities, home.blocked_entities)
    def entity_allowed(self, entity_id: str) -> tuple[bool, str]:
        """home.entities = glob patterns Pakman may control (empty = any entity of an allowed type);
        home.blocked_entities = patterns it may never control. Both are lists in config, edited by connector.home_scope."""
        eid = entity_id.lower()
        for pat in self.cfg.get("home.blocked_entities", []) or []:
            if fnmatch.fnmatchcase(eid, str(pat).lower()):
                return False, f"{entity_id} is on your blocked list (home.blocked_entities)"
        allow = [str(p).lower() for p in (self.cfg.get("home.entities", []) or [])]
        if allow and not any(fnmatch.fnmatchcase(eid, p) for p in allow):
            return False, f"{entity_id} isn't in the devices you allowed me to control (home.entities: {', '.join(allow[:6])})"
        return True, ""

    def health(self) -> str:
        """One real call: GET /api/ answers {"message": "API running."} when the URL and token are right."""
        r = self._req("GET", "/api/")
        msg = str((r or {}).get("message", "")) if isinstance(r, dict) else ""
        if "running" not in msg.lower():
            raise HomeError("Home Assistant answered, but not with 'API running'")
        try:
            cfg = self._req("GET", "/api/config")
            ver = str(cfg.get("version", "")) if isinstance(cfg, dict) else ""
        except HomeError:
            ver = ""
        return "Home Assistant API running" + (f" (version {ver})" if ver else "")

    def allowed_domains(self) -> tuple[str, ...]:
        extra = tuple(self.cfg.get("home.allow_sensitive", False) and SENSITIVE_DOMAINS or ())
        return SAFE_DOMAINS + extra

    # ---- HTTP
    def _req(self, method: str, path: str, body: dict | None = None):
        if not self.configured():
            raise HomeError("Home Assistant isn't set up. Set home.url and store a token: pacman-ai vault set home_assistant_token")
        req = urllib.request.Request(self.base() + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + self._token(), "Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=float(self.cfg.get("home.timeout", 10))) as r:
                raw = r.read(2_000_000).decode(errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise HomeError("Home Assistant rejected the token (401/403)") from None
            if 300 <= e.code < 400:
                raise HomeError("Home Assistant redirected the request; refusing to follow it") from None
            raise HomeError(f"Home Assistant error HTTP {e.code}") from None
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise HomeError(f"couldn't reach Home Assistant: {type(e).__name__}") from None
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise HomeError("Home Assistant sent something that isn't JSON") from None

    # ---- reading
    def states(self) -> list[dict]:
        data = self._req("GET", "/api/states")
        return [s for s in data if isinstance(s, dict) and str(s.get("entity_id", "")).split(".")[0] in READ_DOMAINS]

    @staticmethod
    def _name(s: dict) -> str:
        return str((s.get("attributes") or {}).get("friendly_name") or s.get("entity_id"))

    def list_text(self, domain: str = "") -> str:
        rows = []
        for s in self.states():
            d = s["entity_id"].split(".")[0]
            if domain and d != domain:
                continue
            if d in ("sensor", "binary_sensor") and not domain:
                continue                                        # keep the default list short: controllable things only
            unit = (s.get("attributes") or {}).get("unit_of_measurement", "")
            rows.append(f"{s['entity_id']:<38} {short(self._name(s), 30):<30} {s.get('state')}{unit}")
        return "\n".join(rows[:80]) or "nothing found (check home.url and your token)"

    def resolve(self, text: str, domain: str = "") -> dict:
        """'living room lamp' / 'light.living_room' -> one entity. Ambiguity is an error that lists the candidates."""
        text = text.strip().lower()
        states = self.states()
        if ENTITY_RE.match(text):
            for s in states:
                if s["entity_id"] == text:
                    return s
            raise HomeError(f"no device called {text}")
        words = set(re.findall(r"[a-z0-9]+", text)) - {"the", "my", "a", "light", "lights", "lamp"} if not domain else set(re.findall(r"[a-z0-9]+", text))
        scored = []
        for s in states:
            d = s["entity_id"].split(".")[0]
            if domain and d != domain:
                continue
            name = self._name(s).lower()
            toks = set(re.findall(r"[a-z0-9]+", name + " " + s["entity_id"].replace("_", " ")))
            score = len(words & toks) / max(len(words), 1) + 0.3 * difflib.SequenceMatcher(None, text, name).ratio()
            if score > 0.45:
                scored.append((score, s))
        scored.sort(key=lambda x: -x[0])
        if not scored:
            raise HomeError(f"I couldn't find a device matching '{text}'. Try 'list my smart devices'.")
        if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.15:
            names = ", ".join(f"{x[1]['entity_id']} ({short(self._name(x[1]), 24)})" for x in scored[:4])
            raise HomeError(f"'{text}' could mean several devices: {names}. Say which one.")
        return scored[0][1]

    # ---- acting
    def call(self, entity: str, service: str, data: dict | None = None) -> str:
        ent = self.resolve(entity)
        domain = ent["entity_id"].split(".")[0]
        service = service.strip().lower().replace(" ", "_")
        if domain in SENSITIVE_DOMAINS and not self.cfg.get("home.allow_sensitive", False):
            raise HomeError(f"{domain} devices (locks, garage doors, alarms) are blocked. Enable home.allow_sensitive to allow them (each use will still ask you).")
        if domain not in self.allowed_domains():
            raise HomeError(f"I'm not allowed to control '{domain}' devices.")
        ok, why = self.entity_allowed(ent["entity_id"])
        if not ok:
            raise HomeError(why)
        if service not in SERVICES.get(domain, set()):
            raise HomeError(f"'{service}' isn't an allowed action for {domain}. Allowed: {', '.join(sorted(SERVICES.get(domain, [])))}")
        payload = {"entity_id": ent["entity_id"]}
        for k, v in (data or {}).items():
            if k in DATA_KEYS and isinstance(v, (int, float, str, bool, list)):
                payload[k] = v
        self._req("POST", f"/api/services/{domain}/{service}", payload)
        return f"Done: {service.replace('_', ' ')} {short(self._name(ent), 40)}."

    def risk_of(self, entity: str) -> tuple[int, str]:
        """Risk for the guardian BEFORE the call. Looks at the entity id prefix when possible (no network needed)."""
        m = re.match(r"^([a-z_]+)\.", entity.strip().lower())
        if m:
            if m.group(1) in SENSITIVE_DOMAINS:
                return 3, f"SECURITY DEVICE ({m.group(1)}): {entity[:40]} - check this is really what you want"
            return service_risk(m.group(1)), f"home: {entity[:40]}"
        low = entity.lower()
        if re.search(r"\b(door|lock|garage|gate|alarm|blind|shutter|siren)\b", low):
            return 3, f"home (sensitive): {entity[:40]}"
        return 1, f"home: {entity[:40]}"
