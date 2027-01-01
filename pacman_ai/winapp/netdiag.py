"""'Why is my internet not working?' (blueprint 395/396): read-only network diagnosis on Windows.

gather() collects facts from Windows (adapters, IP/gateway/DNS, Wi-Fi signal) and a few small probes: can the router be
reached, does name lookup (DNS) work, can the internet be reached, and does Windows' own connectivity test page answer
correctly (a wrong answer means a sign-in page, e.g. hotel or school Wi-Fi). diagnose() turns the facts into one plain cause
and what to do - pure, so every case is tested. Nothing is changed; the only traffic is to your router, your DNS server,
1.1.1.1 and Microsoft's connectivity test page (the same one Windows itself uses)."""
from __future__ import annotations

import os
import re
import socket
import subprocess
import time
import urllib.request

NCSI_URL = "http://www.msftconnecttest.com/connecttest.txt"
NCSI_TEXT = "Microsoft Connect Test"

ADAPTERS_PS = r"""
# Get-NetIPConfiguration is avoided on purpose: on some PCs (several virtual adapters) it throws
# "Cannot convert System.Object[] to CimInstance" while filling NetAdapter. The same facts come from the underlying cmdlets.
$ups = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' })
$out = foreach ($a in $ups) {
  $i = [int]$a.ifIndex
  @{ name = [string]$a.Name; desc = [string]$a.InterfaceDescription;
     ipv4 = @(Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.IPAddress });
     gateway = @(Get-NetRoute -InterfaceIndex $i -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.NextHop });
     dns = @(Get-DnsClientServerAddress -InterfaceIndex $i -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { $_.ServerAddresses } | ForEach-Object { [string]$_ });
     speed = [string]$a.LinkSpeed; media = [string]$a.PhysicalMediaType }
}
@{ up = @($out); down = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -ne 'Up' } |
     ForEach-Object { [string]$_.Name }) } | ConvertTo-Json -Compress -Depth 4
"""

PING_PS = r"""
$r = @{}
foreach ($h in @($A.hosts)) { try { $p = (New-Object System.Net.NetworkInformation.Ping).Send([string]$h, 1200)
  $r[[string]$h] = if ($p.Status -eq 'Success') { [int]$p.RoundtripTime } else { -1 } } catch { $r[[string]$h] = -1 } }
$r | ConvertTo-Json -Compress
"""


def parse_wlan(text: str) -> dict | None:
    """`netsh wlan show interfaces` -> {ssid, signal}; None when there's no connected Wi-Fi.

    netsh's labels are translated ("Status : Verbunden", "Signal : 80 %"), so this doesn't read them: the SSID line is
    called SSID in every language and only appears while connected, and the signal is the one value that is a percentage."""
    if not text:
        return None
    english = re.search(r"^\s*State\s*:\s*(\S+)", text, re.I | re.M)
    if english and english.group(1).lower() != "connected":
        return None
    ssid = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", text, re.M)
    if not ssid or not ssid.group(1):
        return None
    sig = re.search(r"^[^:\n]+:\s*(\d{1,3})\s*%\s*$", text, re.M)
    return {"ssid": ssid.group(1), "signal": int(sig.group(1)) if sig else None}


def _ms(fn) -> tuple[bool, float | None, str]:
    t0 = time.perf_counter()
    try:
        fn()
        return True, round((time.perf_counter() - t0) * 1000), ""
    except Exception as e:  # noqa: BLE001
        return False, None, f"{type(e).__name__}: {str(e)[:120]}"


def gather(runner=None) -> dict:
    from . import winps
    facts: dict = {"adapters": [], "down": [], "wifi": None, "gateway_ms": None, "dns_ok": None, "dns_ms": None, "internet_ok": None,
                   "internet_ms": None, "ncsi": None, "errors": []}
    try:
        a = winps.run_json(ADAPTERS_PS, timeout=25, runner=runner) or {}
        facts["adapters"], facts["down"] = winps.as_list(a.get("up")), winps.as_list(a.get("down"))
    except RuntimeError as e:
        facts["errors"].append(f"adapters: {e}")
    try:
        out = (runner or subprocess.run)(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True, timeout=10,
                                         encoding="oem" if os.name == "nt" else None,   # console tools write the OEM code page:
                                         errors="replace",                              # an SSID like "Café" came out garbled
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        facts["wifi"] = parse_wlan(out)
    except (OSError, subprocess.SubprocessError):
        pass
    gws = [g for ad in facts["adapters"] for g in winps.as_list(ad.get("gateway")) if g]
    if gws:
        try:
            r = winps.run_json(PING_PS, {"hosts": gws[:1]}, timeout=10, runner=runner) or {}
            v = r.get(gws[0])
            facts["gateway_ms"] = int(v) if v is not None and int(v) >= 0 else -1
        except (RuntimeError, ValueError, TypeError) as e:
            facts["errors"].append(f"gateway: {e}")
    facts["dns_ok"], facts["dns_ms"], _ = _ms(lambda: socket.getaddrinfo("www.microsoft.com", 443))
    facts["internet_ok"], facts["internet_ms"], _ = _ms(lambda: socket.create_connection(("1.1.1.1", 443), timeout=3).close())
    if facts["dns_ok"]:
        try:
            with urllib.request.urlopen(NCSI_URL, timeout=4) as r:
                facts["ncsi"] = r.read(200).decode("utf-8", "replace").strip() == NCSI_TEXT
        except Exception:  # noqa: BLE001
            facts["ncsi"] = None
    return facts


def diagnose(f: dict) -> dict:
    """Facts -> {"ok": bool, "cause": short sentence, "fix": what to do, "details": [...]}. First failing layer wins."""
    ads = f.get("adapters") or []
    details = []
    for a in ads:
        ip = ", ".join(a.get("ipv4") or []) or "no address"
        gw = ", ".join(a.get("gateway") or []) or "none"
        details.append(f"{a.get('name')}: {ip}, router {gw}, DNS {', '.join(a.get('dns') or []) or 'none'}, {a.get('speed') or '?'}")
    wifi = f.get("wifi")
    if wifi:
        details.append(f"Wi-Fi '{wifi.get('ssid')}', signal {wifi.get('signal')}%")
    weak = bool(wifi and wifi.get("signal") is not None and wifi["signal"] < 40)

    def out(ok, cause, fix):
        if weak and not ok:
            fix += " The Wi-Fi signal is weak too - move closer to the router if you can."
        return {"ok": ok, "cause": cause, "fix": fix, "details": details}

    if not ads:
        return out(False, "This PC isn't connected to any network.",
                   "Turn Wi-Fi on (or plug the cable in) and pick your network." + (f" Adapters that are down: {', '.join(f['down'])}." if f.get("down") else ""))
    if not any(a.get("gateway") for a in ads):
        if any(str(ip).startswith("169.254.") for a in ads for ip in (a.get("ipv4") or [])):
            return out(False, "Connected, but the router didn't give this PC an address (DHCP failed).",
                       "Restart the router, or disconnect and reconnect to the network.")
        return out(False, "Connected to a network that has no route to the internet (no router/gateway).",
                   "Check you're on the right network; restarting the router usually fixes this.")
    if f.get("gateway_ms") == -1 and not f.get("internet_ok"):
        return out(False, "This PC can't reach your router.", "Move closer or reconnect to the Wi-Fi, or check the cable; then restart the router.")
    if not f.get("internet_ok") and not f.get("dns_ok"):
        return out(False, "Your router answers, but the internet doesn't: the problem is the router or your internet provider.",
                   "Restart the router/modem; if that doesn't help, check your provider's outage page from your phone.")
    if f.get("internet_ok") and not f.get("dns_ok"):
        return out(False, "The internet is reachable, but looking up website names (DNS) fails.",
                   "Restart the router; if it keeps happening, set your DNS to 1.1.1.1 in Settings > Network > your connection.")
    if f.get("ncsi") is False:
        return out(False, "This network wants you to sign in first (a hotel, school or café sign-in page).",
                   "Open a browser and go to any website; the sign-in page should appear.")
    slow = (f.get("dns_ms") or 0) > 800 or (f.get("gateway_ms") or 0) > 150
    return out(True, "The internet is working." + (" It's slow right now, though." if slow else ""),
               ("DNS took " + str(f.get("dns_ms")) + " ms; restarting the router can help." if slow else "Nothing to fix.")
               + ("" if not weak else " The Wi-Fi signal is weak - closer to the router will be faster."))


def report(f: dict | None = None) -> str:
    f = f if f is not None else gather()
    d = diagnose(f)
    probes = (f"router {('no reply' if f.get('gateway_ms') == -1 else str(f.get('gateway_ms')) + ' ms') if f.get('gateway_ms') is not None else 'not tested'}, "
              f"DNS {('ok ' + str(f.get('dns_ms')) + ' ms') if f.get('dns_ok') else 'failed'}, "
              f"internet {('ok ' + str(f.get('internet_ms')) + ' ms') if f.get('internet_ok') else 'unreachable'}")
    return "\n".join([d["cause"], "What to do: " + d["fix"], "Checks: " + probes] + ["  " + x for x in d["details"]])
