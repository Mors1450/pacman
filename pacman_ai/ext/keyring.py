"""Remember the vault password in your desktop keyring, so PacMan can unlock its vault at login without anyone typing.

Uses `secret-tool` (package libsecret-tools), i.e. the same GNOME/KDE keyring your browser uses; it is unlocked when you log in to the desktop.
Honest trade-off: this is CONVENIENCE, not extra security. Anything running as you after login can ask the keyring for the password, and the
keyring password is usually your login password. The vault file itself is still encrypted at rest. Don't use it if that bothers you:
`pacman-ai vault-forget` removes it, and without it PacMan simply runs with the vault locked (features that need stored keys are off)."""
from __future__ import annotations

import getpass
import shutil
import subprocess

ATTRS = ["service", "pacman-ai", "kind", "vault"]


def _run(cmd: list[str], inp: str | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, input=inp, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""
    return r.returncode, r.stdout


def available(which=shutil.which) -> bool:
    return bool(which("secret-tool"))


def fetch(runner=_run, which=shutil.which) -> str | None:
    """The remembered vault password, or None (no tool, no keyring session, nothing stored). Never raises, never prompts."""
    if not available(which):
        return None
    rc, out = runner(["secret-tool", "lookup"] + ATTRS, None)
    out = (out or "").rstrip("\n")
    return out if rc == 0 and out else None


def store(password: str, runner=_run, which=shutil.which) -> bool:
    if not available(which) or not password:
        return False
    rc, _ = runner(["secret-tool", "store", "--label=PacMan vault"] + ATTRS, password)
    return rc == 0


def clear(runner=_run, which=shutil.which) -> bool:
    if not available(which):
        return False
    rc, _ = runner(["secret-tool", "clear"] + ATTRS, None)
    return rc == 0


def remember_interactive(runner=_run, ask=getpass.getpass, vault_factory=None) -> tuple[bool, str]:
    """Ask for the vault password once, check it really opens the vault, then keep it in the keyring."""
    from .vault import Vault, VaultError
    if not available():
        return False, "needs the keyring tool: sudo apt install libsecret-tools"
    v = (vault_factory or Vault)()
    if not v.exists():
        return False, "there is no vault yet (pacman-ai setup creates one)"
    try:
        pw = ask("  Vault password to remember: ")
    except (EOFError, KeyboardInterrupt):
        return False, "cancelled"
    try:
        v.unlock(pw)
    except VaultError as e:
        return False, str(e)
    if not store(pw, runner):
        return False, "the keyring refused it (is your desktop keyring unlocked? log in to the desktop session and try again)"
    return True, "remembered - PacMan will unlock its vault by itself from now on (undo: pacman-ai vault-forget)"
