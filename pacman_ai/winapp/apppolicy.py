"""Per-app input permissions (blueprint 124): which windows Pakman may type into or click.

Every keyboard and mouse injection checks the window it lands in. Keys go to the foreground window; a click goes to the top-level
window under the point. The check reads that window's process and refuses when any of these holds:
* the window belongs to Pakman itself. Its approval prompts are yours to click, and an agent must never approve its own action;
* it is a Windows sign-in or security surface, or a password manager (a built-in list the settings can't loosen);
* it is on the user's own block list (`control.blocked_apps`);
* an allow-list is set (`control.allowed_apps`) and the app isn't on it.
UI Automation actions (ui.act) use the same check on the element's window.
"""
from __future__ import annotations

import os

ALWAYS_BLOCKED = {
    "consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe", "securityhealthsystray.exe",
    "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "lastpass.exe", "dashlane.exe", "nordpass.exe",
    "enpass.exe", "roboform.exe", "proton pass.exe", "keeper.exe",
}


def _names(value) -> set[str]:
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    out = set()
    for v in value or ():
        v = str(v).strip().lower()
        if v:
            out.add(v if v.endswith(".exe") else v + ".exe")
    return out


def decide(process: str, pid: int, cfg=None, own_pid: int | None = None) -> str:
    """'' when input is allowed, else the reason (shown to the user). Pure apart from cfg."""
    own = os.getpid() if own_pid is None else own_pid
    name = (process or "").lower()
    if pid and pid == own:
        return "into Pakman's own window - its buttons (approvals included) are yours to click"
    if not name:
        return "into a window whose program Windows won't name (it may run as administrator)"
    if name in ALWAYS_BLOCKED:
        return f"into {name}: sign-in, security and password-manager windows are never controlled by Pakman"
    blocked = _names(cfg.get("control.blocked_apps", []) if cfg is not None else [])
    if name in blocked:
        return f"into {name}: it's on your blocked list (Settings > Security, or say 'allow Pakman to control {name[:-4]}')"
    allowed = _names(cfg.get("control.allowed_apps", []) if cfg is not None else [])
    if allowed and name not in allowed:
        return f"into {name}: only these apps are allowed - {', '.join(sorted(allowed))}"
    return ""


def describe(cfg) -> str:
    blocked = sorted(_names(cfg.get("control.blocked_apps", [])))
    allowed = sorted(_names(cfg.get("control.allowed_apps", [])))
    out = ["Apps Pakman may type into and click:",
           "  " + ("ONLY " + ", ".join(allowed) if allowed else "any app, except the ones below")]
    out.append("  Blocked by you: " + (", ".join(blocked) or "none"))
    out.append("  Always blocked: Pakman's own window, Windows sign-in/security prompts and password managers ("
               + ", ".join(sorted(ALWAYS_BLOCKED)[:6]) + ", ...)")
    return "\n".join(out)


def block(cfg, name: str) -> str:
    n = next(iter(_names([name])), "")
    if not n:
        raise ValueError("say which app, e.g. 'discord'")
    cur = sorted(_names(cfg.get("control.blocked_apps", [])) | {n})
    cfg.set("control.blocked_apps", cur)
    allowed = _names(cfg.get("control.allowed_apps", []))
    if n in allowed:
        cfg.set("control.allowed_apps", sorted(allowed - {n}))
    return f"Pakman won't type into or click {n} any more."


def unblock(cfg, name: str) -> str:
    n = next(iter(_names([name])), "")
    if not n:
        raise ValueError("say which app")
    if n in ALWAYS_BLOCKED:
        raise PermissionError(f"{n} is a sign-in, security or password-manager window; that block can't be lifted")
    cur = _names(cfg.get("control.blocked_apps", []))
    if n not in cur:
        allowed = _names(cfg.get("control.allowed_apps", []))
        if allowed and n not in allowed:
            cfg.set("control.allowed_apps", sorted(allowed | {n}))
            return f"Added {n} to the apps Pakman may control."
        return f"{n} wasn't blocked."
    cfg.set("control.blocked_apps", sorted(cur - {n}))
    return f"Pakman may type into and click {n} again."
