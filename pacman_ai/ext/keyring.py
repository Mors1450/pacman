"""Remember the vault password on this PC so Pakman unlocks its vault by itself when it starts.

Windows DPAPI (CryptProtectData, the same per-user protection Edge and Chrome use for saved passwords): the password is encrypted
with a key tied to YOUR Windows account on THIS PC and written to %APPDATA%\\PacMan\\vault.remember. Another Windows user, or the file
copied to another PC, cannot decrypt it.

Honest trade-off: this is CONVENIENCE, not extra security. Any program running as you can ask Windows to decrypt it, the same as your
browser's saved passwords. The vault file itself stays encrypted. "Forget" (Settings > Vault, or `vault-remember --forget`) deletes it,
and without it Pakman simply starts with the vault locked."""
from __future__ import annotations

import getpass
import os

from .. import paths
from ..compat import IS_WIN

FILE = "vault.remember"
_ENTROPY = b"Pakman vault password v1"         # extra input to DPAPI so other programs using plain DPAPI can't read our blob by accident
_UI_FORBIDDEN = 0x1                            # CRYPTPROTECT_UI_FORBIDDEN: never show a Windows dialog


class _Dpapi:
    """Thin ctypes wrapper over crypt32 CryptProtectData / CryptUnprotectData (current user scope)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct = ctypes

        class Blob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
        self.Blob = Blob
        self.crypt32, self.kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        P = ctypes.POINTER(Blob)
        self.crypt32.CryptProtectData.argtypes = [P, wintypes.LPCWSTR, P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, P]
        self.crypt32.CryptProtectData.restype = wintypes.BOOL
        self.crypt32.CryptUnprotectData.argtypes = [P, ctypes.c_void_p, P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, P]
        self.crypt32.CryptUnprotectData.restype = wintypes.BOOL
        self.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        self.kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(self, data: bytes):
        buf = self.ct.create_string_buffer(data, len(data))
        return self.Blob(len(data), self.ct.cast(buf, self.ct.POINTER(self.ct.c_char))), buf      # keep buf alive with the blob

    def _call(self, fn, data: bytes, *extra) -> bytes:
        inp, keep1 = self._blob(data)
        ent, keep2 = self._blob(_ENTROPY)
        out = self.Blob()
        if not fn(self.ct.byref(inp), *extra, self.ct.byref(ent), None, None, _UI_FORBIDDEN, self.ct.byref(out)):
            raise OSError(self.ct.GetLastError(), "Windows DPAPI refused")
        try:
            return self.ct.string_at(out.pbData, out.cbData)
        finally:
            self.kernel32.LocalFree(out.pbData)

    def protect(self, data: bytes) -> bytes:
        return self._call(self.crypt32.CryptProtectData, data, "Pakman vault")

    def unprotect(self, data: bytes) -> bytes:
        return self._call(self.crypt32.CryptUnprotectData, data, None)


def _api(api=None):
    if api is not None:
        return api
    if not IS_WIN:
        return None
    try:
        return _Dpapi()
    except (OSError, AttributeError):
        return None


def available(api=None) -> bool:
    return _api(api) is not None


def remembered() -> bool:
    return paths.file(FILE).exists()


def fetch(api=None) -> str | None:
    """The remembered vault password, or None (nothing stored, another user's file, corrupted). Never raises, never prompts."""
    a, f = _api(api), paths.file(FILE)
    if a is None or not f.exists():
        return None
    try:
        return a.unprotect(f.read_bytes()).decode("utf-8") or None
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def store(password: str, api=None) -> bool:
    a = _api(api)
    if a is None or not password:
        return False
    try:
        blob = a.protect(password.encode("utf-8"))
    except OSError:
        return False
    f = paths.file(FILE)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, f)                                                    # atomic: never a half-written file
    return True


def clear() -> bool:
    f = paths.file(FILE)
    if not f.exists():
        return False
    f.unlink()
    return True


def remember_interactive(api=None, ask=getpass.getpass, vault_factory=None) -> tuple[bool, str]:
    """Ask for the vault password once, check it really opens the vault, then remember it with DPAPI."""
    from .vault import Vault, VaultError
    if not available(api):
        return False, "remembering the vault password needs Windows (DPAPI)"
    v = (vault_factory or Vault)()
    if not v.exists():
        return False, "there is no vault yet (create one in Settings > Vault)"
    try:
        pw = ask("  Vault password to remember: ")
    except (EOFError, KeyboardInterrupt):
        return False, "cancelled"
    try:
        v.unlock(pw)
    except VaultError as e:
        return False, str(e)
    if not store(pw, api):
        return False, "Windows refused to protect it (DPAPI error)"
    return True, "remembered - Pakman will unlock its vault by itself on this PC (undo: vault-remember --forget)"
