"""Pairing, paired devices and request authentication for the phone companion.

Design (see docs/COMPANION.md for the threat model):
 * PAIRING CODE: shown on the PC only, 8 characters (40 bits), valid PAIR_TTL seconds, single use. Only its SHA-256 is kept.
   PAIR_MAX_FAILS wrong codes burn the code and lock pairing for PAIR_LOCK seconds.
 * DEVICE SECRET: 32 random bytes handed to the phone once, at pairing. The PC keeps only salt + SHA-256(salt + secret), so the
   device list on disk can't be used to log in as the phone.
 * SESSION: the phone proves it holds the secret (over the pinned TLS channel) and gets a random session key that lives in
   memory only (SESSION_TTL). Revoking a device kills its sessions at once; restarting Pakman kills them all.
 * EVERY OTHER REQUEST: HMAC-SHA256(session key, METHOD \\n PATH \\n TS \\n NONCE \\n SHA256(BODY)). The timestamp must be
   within the clock-skew window and the nonce must be new (replay protection); nonces are remembered for twice the window.
 * LOCKOUT: repeated authentication failures from one address lock that address; a global cap stops spread-out guessing.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

PAIR_TTL = 300
PAIR_MAX_FAILS = 5
PAIR_LOCK = 900
SESSION_TTL = 12 * 3600
SKEW = 60
NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
DEVICE_RE = re.compile(r"^(?:lan|tg)-[A-Za-z0-9_-]{1,40}$")
_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"            # no 0/O, 1/I/L, U: easy to read off a screen and type on a phone


class AuthError(Exception):
    """Authentication failed. The message is safe to log but is NOT sent to the client (it only gets 'unauthorized')."""


def device_check(secret: bytes) -> str:
    """A 6-digit code both screens can show (blueprint 472): the PC computes it when it issues the secret, the phone computes
    it from the secret it received (WebCrypto HMAC). Matching codes = the device in the list is the phone in your hand.
    20 bits of an HMAC: it can't be turned back into the secret or used to sign in."""
    d = hmac.new(secret, b"pakman-device-check", hashlib.sha256).digest()
    n = int.from_bytes(d[:4], "big") % 1_000_000
    return f"{n // 1000:03d} {n % 1000:03d}"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    s = str(s or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", s):
        raise ValueError("bad encoding")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def body_hash(body: bytes) -> str:
    return hashlib.sha256(body or b"").hexdigest()


def canonical(method: str, path: str, ts: str, nonce: str, body: bytes) -> bytes:
    return f"{method.upper()}\n{path}\n{ts}\n{nonce}\n{body_hash(body)}".encode("utf-8")


def sign(key: bytes, method: str, path: str, ts: str, nonce: str, body: bytes) -> str:
    """What the phone page computes (with WebCrypto) for every request after login."""
    return hmac.new(key, canonical(method, path, ts, nonce, body), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- paired devices
class DeviceStore:
    """Paired devices in a small JSON file in Pakman's data folder. Secrets are never stored, only salted hashes."""

    def __init__(self, path: Path, clock=time.time):
        self.path, self.clock = Path(path), clock
        self._lock = threading.RLock()
        self._seen_write: dict[str, float] = {}

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)                                       # atomic on Windows (same folder)

    @staticmethod
    def _public(d: dict) -> dict:
        return {k: d.get(k) for k in ("id", "name", "kind", "paired", "last_seen", "revoked", "check")}

    def list(self, include_revoked: bool = False) -> list[dict]:
        with self._lock:
            devs = self._load()
        out = [self._public(d) for d in devs.values() if include_revoked or not d.get("revoked")]
        return sorted(out, key=lambda d: d.get("paired") or 0)

    def get(self, device_id: str) -> dict | None:
        with self._lock:
            d = self._load().get(str(device_id))
        return dict(d) if d else None

    def active(self, device_id: str) -> bool:
        d = self.get(device_id)
        return bool(d and not d.get("revoked"))

    def add_lan(self, name: str) -> tuple[str, str]:
        """A new phone paired over the LAN. Returns (device_id, secret). The secret leaves this function exactly once."""
        secret, salt = secrets.token_bytes(32), secrets.token_bytes(16)
        device_id = "lan-" + secrets.token_hex(6)
        rec = {"id": device_id, "name": clean_name(name) or "Phone", "kind": "lan", "paired": round(self.clock(), 1),
               "last_seen": None, "revoked": None, "salt": salt.hex(), "verifier": hashlib.sha256(salt + secret).hexdigest(),
               "check": device_check(secret)}
        with self._lock:
            data = self._load()
            data[device_id] = rec
            self._save(data)
        return device_id, _b64(secret)

    def add_telegram(self, chat_id: int) -> str:
        device_id = f"tg-{int(chat_id)}"
        with self._lock:
            data = self._load()
            data[device_id] = {"id": device_id, "name": f"Telegram chat ...{str(chat_id)[-4:]}", "kind": "telegram",
                               "paired": round(self.clock(), 1), "last_seen": None, "revoked": None}
            self._save(data)
        return device_id

    def check_secret(self, device_id: str, secret: str) -> bool:
        d = self.get(device_id)
        if not d or d.get("revoked") or d.get("kind") != "lan" or not d.get("verifier"):
            hmac.compare_digest("0" * 64, hashlib.sha256(b"x").hexdigest())  # same work either way
            return False
        try:
            raw = _unb64(secret)
        except ValueError:
            return False
        return hmac.compare_digest(hashlib.sha256(bytes.fromhex(d["salt"]) + raw).hexdigest(), d["verifier"])

    def touch(self, device_id: str) -> None:
        now = self.clock()
        if now - self._seen_write.get(device_id, 0) < 30:                # don't rewrite the file on every poll
            return
        self._seen_write[device_id] = now
        with self._lock:
            data = self._load()
            if device_id in data and not data[device_id].get("revoked"):
                data[device_id]["last_seen"] = round(now, 1)
                self._save(data)

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            data = self._load()
            d = data.get(str(device_id))
            if not d or d.get("revoked"):
                return False
            d["revoked"] = round(self.clock(), 1)
            d.pop("verifier", None)                                     # the secret can never work again, even if "un-revoked" by hand
            d.pop("salt", None)
            self._save(data)
        return True

    def revoke_all(self) -> list[str]:
        with self._lock:
            ids = [d["id"] for d in self._load().values() if not d.get("revoked")]
            for i in ids:
                self.revoke(i)
        return ids


def clean_name(name: str) -> str:
    return re.sub(r"[^\w .'()-]", "", str(name or ""))[:40].strip()


# ---------------------------------------------------------------- pairing code
class PairingCode:
    def __init__(self, clock=time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._hash, self._expires, self._fails, self._locked_until = "", 0.0, 0, 0.0

    @staticmethod
    def _h(code: str) -> str:
        return hashlib.sha256(re.sub(r"[\s-]", "", str(code or "")).upper().encode()).hexdigest()

    def locked(self) -> bool:
        return self.clock() < self._locked_until

    def new(self) -> str:
        with self._lock:
            if self.locked():
                raise RuntimeError("pairing is locked after too many wrong codes; try again in a few minutes")
            raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
            self._hash, self._expires, self._fails = self._h(raw), self.clock() + PAIR_TTL, 0
        return raw[:4] + "-" + raw[4:]

    def open(self) -> bool:
        return bool(self._hash) and self.clock() < self._expires and not self.locked()

    def cancel(self) -> None:
        with self._lock:
            self._hash, self._expires = "", 0.0

    def redeem(self, code: str) -> tuple[bool, str]:
        with self._lock:
            if self.locked():
                return False, "pairing is locked"
            if not self._hash or self.clock() > self._expires:
                self._hash = ""
                return False, "no pairing code is open (make one on the PC)"
            if not hmac.compare_digest(self._h(code), self._hash):
                self._fails += 1
                if self._fails >= PAIR_MAX_FAILS:
                    self._hash, self._locked_until = "", self.clock() + PAIR_LOCK
                    return False, "too many wrong codes: pairing locked"
                return False, "wrong code"
            self._hash, self._expires = "", 0.0                         # single use
            return True, "ok"


# ---------------------------------------------------------------- lockout + rate limit
class Lockout:
    """Counts authentication failures per key (an IP address) and overall."""

    def __init__(self, per_key: int = 8, overall: int = 40, window: float = 600, lock_secs: float = 900, clock=time.time):
        self.per_key, self.overall, self.window, self.lock_secs, self.clock = per_key, overall, window, lock_secs, clock
        self._fails: dict[str, list[float]] = {}
        self._all: list[float] = []
        self._locked: dict[str, float] = {}
        self._global_until = 0.0
        self._lock = threading.Lock()

    def locked(self, key: str) -> bool:
        now = self.clock()
        return now < self._global_until or now < self._locked.get(key, 0)

    def fail(self, key: str) -> None:
        now = self.clock()
        with self._lock:
            f = [t for t in self._fails.get(key, []) if now - t < self.window] + [now]
            self._fails[key] = f
            self._all = [t for t in self._all if now - t < self.window] + [now]
            if len(f) >= self.per_key:
                self._locked[key] = now + self.lock_secs
            if len(self._all) >= self.overall:
                self._global_until = now + self.lock_secs / 3

    def ok(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


class RateLimit:
    def __init__(self, per_minute: int, clock=time.time):
        self.per_minute, self.clock = per_minute, clock
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self._lock:
            h = [t for t in self._hits.get(key, []) if now - t < 60] + [now]
            self._hits[key] = h
            if len(self._hits) > 5000:                                  # bounded memory under a flood of addresses
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < 60}
        return len(h) <= self.per_minute


# ---------------------------------------------------------------- sessions + request signatures
class Sessions:
    def __init__(self, ttl: float = SESSION_TTL, skew: float = SKEW, clock=time.time):
        self.ttl, self.skew, self.clock = ttl, skew, clock
        self._s: dict[str, dict] = {}
        self._lock = threading.Lock()

    def open(self, device_id: str) -> tuple[str, str]:
        sid, key = secrets.token_urlsafe(18), secrets.token_bytes(32)
        with self._lock:
            now = self.clock()
            self._s = {k: v for k, v in self._s.items() if v["expires"] > now}
            self._s[sid] = {"device": device_id, "key": key, "expires": now + self.ttl, "nonces": {}}
        return sid, _b64(key)

    def drop_device(self, device_id: str) -> int:
        with self._lock:
            gone = [k for k, v in self._s.items() if v["device"] == device_id]
            for k in gone:
                del self._s[k]
        return len(gone)

    def drop_all(self) -> int:
        with self._lock:
            n = len(self._s)
            self._s.clear()
        return n

    def count(self, device_id: str | None = None) -> int:
        now = self.clock()
        return sum(1 for v in self._s.values() if v["expires"] > now and (device_id is None or v["device"] == device_id))

    def verify(self, method: str, path: str, headers, body: bytes) -> str:
        """Returns the device id, or raises AuthError. headers: a mapping with X-PM-Session/Ts/Nonce/Sig."""
        sid = str(headers.get("X-PM-Session") or "")
        ts, nonce, sig = str(headers.get("X-PM-Ts") or ""), str(headers.get("X-PM-Nonce") or ""), str(headers.get("X-PM-Sig") or "")
        if not (sid and ts and nonce and sig):
            raise AuthError("missing signature headers")
        if not re.fullmatch(r"\d{9,11}", ts) or not NONCE_RE.match(nonce) or not re.fullmatch(r"[0-9a-f]{64}", sig):
            raise AuthError("malformed signature headers")
        now = self.clock()
        with self._lock:
            s = self._s.get(sid)
            if not s or s["expires"] <= now:
                raise AuthError("unknown or expired session")
            want = sign(s["key"], method, path, ts, nonce, body)
            if not hmac.compare_digest(want, sig):
                raise AuthError("bad signature")
            if abs(now - int(ts)) > self.skew:                          # checked after the MAC: a forged ts can't probe the clock
                raise AuthError("timestamp outside the clock-skew window")
            ns = s["nonces"]
            if nonce in ns:
                raise AuthError("replayed request (nonce already used)")
            for k in [k for k, t in ns.items() if now - t > 2 * self.skew]:
                del ns[k]
            if len(ns) > 20000:
                raise AuthError("too many requests in the replay window")
            ns[nonce] = now
            return s["device"]
