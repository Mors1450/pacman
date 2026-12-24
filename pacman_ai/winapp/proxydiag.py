"""Proxy configuration diagnostics (blueprint 431), read-only.

Windows has three places a proxy can hide, and they disagree more often than you'd think:
* the user's internet settings (WinINET: Edge, Chrome and most apps): HKCU ...\\Internet Settings ProxyEnable/ProxyServer/
  ProxyOverride/AutoConfigURL/AutoDetect;
* the machine WinHTTP proxy (Windows Update, services): `netsh winhttp show proxy`;
* HTTP_PROXY / HTTPS_PROXY / NO_PROXY environment variables (Python, Git, npm and other command-line tools).
An unexpected proxy is also a classic sign of adware or malware redirecting traffic, so this says where each setting is from.
"""
from __future__ import annotations

import os
import re
import subprocess

KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


def wininet() -> dict:
    import winreg
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            for name in ("ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL", "AutoDetect"):
                try:
                    out[name] = winreg.QueryValueEx(k, name)[0]
                except OSError:
                    pass
    except OSError:
        pass
    return out


def winhttp(run=None) -> str:
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, timeout=10,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout)
    try:
        text = runner(["netsh", "winhttp", "show", "proxy"]) or ""
    except (OSError, subprocess.SubprocessError):
        return ""
    if re.search(r"Direct access \(no proxy server\)", text, re.I):
        return "direct"
    m = re.search(r"Proxy Server\(s\)\s*:\s*(\S+)", text, re.I)
    return m.group(1) if m else ""


def _hide_credentials(value: str) -> str:
    return re.sub(r"//[^/@\s]+@", "//***@", str(value or ""))


def analyse(inet: dict, http: str, env: dict) -> list[tuple[str, str]]:
    """[(level, finding)]. Pure."""
    out = []
    on = bool(inet.get("ProxyEnable"))
    server = str(inet.get("ProxyServer") or "")
    pac = str(inet.get("AutoConfigURL") or "")
    if on and server:
        local = re.match(r"^(?:https?=)?(?:127\.0\.0\.1|localhost|\[::1\])[:;]", server, re.I)
        out.append(("medium" if not local else "info",
                    f"Apps use a proxy: {_hide_credentials(server)}" + (" (on this PC - often a VPN, filter or debugging tool)" if local else
                                                                         ". If you didn't set this up (school, work or VPN), it may be redirecting your traffic.")))
    elif on and not server:
        out.append(("medium", "The proxy is switched ON but no server is set - that breaks browsing in some apps"))
    if pac:
        out.append(("medium", f"An automatic proxy script is set: {pac[:120]}. Fine for school/work networks; unexpected otherwise."))
    if http and http != "direct":
        out.append(("info", f"Windows services (Windows Update, Store) use the WinHTTP proxy {http}"))
    if on and server and http == "direct":
        out.append(("low", "Apps use a proxy but Windows services go direct - if updates fail on this network, that mismatch is why"))
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        if env.get(name):
            out.append(("info", f"Command-line tools use {name}={_hide_credentials(env[name])[:100]}"))
    return out


def report(inet: dict | None = None, http: str | None = None, env: dict | None = None) -> str:
    inet = wininet() if inet is None else inet
    http = winhttp() if http is None else http
    env = dict(os.environ) if env is None else env
    found = analyse(inet, http, env)
    if not found:
        return "No proxy is set anywhere: apps, Windows services and command-line tools all connect directly."
    return "Proxy settings:\n" + "\n".join(f"[{lv}] {txt}" for lv, txt in found) + \
        "\n(Read-only. Change the app proxy in Settings > Network & internet > Proxy.)"
