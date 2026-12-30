"""Secure credential vault: AES-based Fernet encryption, key derived from your master password with scrypt.
Secret values are never put in prompts or logs - they are registered with the redactor on unlock."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
from pathlib import Path

from .. import paths
from ..util import register_secret, clear_secrets

SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


class VaultError(Exception):
    pass


def _fernet(key: bytes):
    try:
        from cryptography.fernet import Fernet
    except ImportError as e:
        raise VaultError("the 'cryptography' package is required for the vault (reinstall Pakman)") from e
    return Fernet(base64.urlsafe_b64encode(key))


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=128 * 1024 * 1024)


class Vault:
    def __init__(self, path: str | Path | None = None, audit=None):
        self.path = Path(path) if path else paths.file("vault.enc")
        self.audit = audit
        self._data: dict | None = None
        self._key: bytes | None = None
        self._lock = threading.Lock()

    def exists(self) -> bool:
        return self.path.exists()

    @property
    def locked(self) -> bool:
        return self._data is None

    def init(self, password: str) -> None:
        if self.exists():
            raise VaultError("vault already exists")
        if len(password) < 8:
            raise VaultError("master password must be at least 8 characters")
        salt = os.urandom(16)
        self._key = _derive(password, salt, **SCRYPT)
        self._data = {}
        self._write(salt)
        if self.audit:
            self.audit.log("vault_init")

    def unlock(self, password: str) -> None:
        try:
            meta = json.loads(self.path.read_text(encoding="utf-8"))
            salt = base64.b64decode(meta["salt"])
            key = _derive(password, salt, meta["n"], meta["r"], meta["p"])
            plain = _fernet(key).decrypt(meta["data"].encode())
        except VaultError:
            raise
        except Exception as e:
            if self.audit:
                self.audit.log("vault_unlock_failed")
            raise VaultError("wrong password or corrupted vault") from e
        with self._lock:
            self._key, self._data = key, json.loads(plain)
        for entry in self._data.values():
            register_secret(entry.get("value"))
        if self.audit:
            self.audit.log("vault_unlock")

    def lock(self) -> None:
        with self._lock:
            self._key = self._data = None
        clear_secrets()

    def _write(self, salt: bytes | None = None) -> None:
        if salt is None:
            salt = base64.b64decode(json.loads(self.path.read_text(encoding="utf-8"))["salt"])
        token = _fernet(self._key).encrypt(json.dumps(self._data).encode()).decode()
        meta = {"v": 1, "kdf": "scrypt", **SCRYPT, "salt": base64.b64encode(salt).decode(), "data": token}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def _need_unlocked(self):
        if self._data is None:
            raise VaultError("vault is locked")

    def set(self, name: str, value: str) -> None:
        self._need_unlocked()
        with self._lock:
            self._data[name] = {"value": value, "updated": time.time()}
            self._write()
        register_secret(value)
        if self.audit:
            self.audit.log("vault_set", name=name)

    def set_many(self, items: dict[str, str]) -> int:
        """Several secrets in ONE encrypted write (a 400-row password import was 400 re-encryptions and file swaps, measured
        slow on CI-Windows). Audited as one entry listing the names - never the values."""
        self._need_unlocked()
        items = {str(k): str(v) for k, v in (items or {}).items()}
        if not items:
            return 0
        with self._lock:
            now = time.time()
            for name, value in items.items():
                self._data[name] = {"value": value, "updated": now}
            self._write()
        for value in items.values():
            register_secret(value)
        if self.audit:
            self.audit.log("vault_set_many", count=len(items), names=sorted(items)[:500])
        return len(items)

    def get(self, name: str) -> str | None:
        if self._data is None:
            return None
        entry = self._data.get(name)
        return entry["value"] if entry else None

    def delete(self, name: str) -> bool:
        self._need_unlocked()
        with self._lock:
            gone = self._data.pop(name, None) is not None
            if gone:
                self._write()
        if gone and self.audit:
            self.audit.log("vault_delete", name=name)
        return gone

    def names(self) -> list[str]:
        self._need_unlocked()
        return sorted(self._data)
