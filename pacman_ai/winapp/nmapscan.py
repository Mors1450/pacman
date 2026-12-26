"""Nmap for hosts you own or are authorised to test, and nothing else (blueprint 418; safety gates 435-437).

Scope, checked on every address a target resolves to:
* this PC itself (loopback);
* addresses inside this PC's own private subnet(s), at most a /24 at a time (the same rule as winapp/lan.py);
* targets the user put on the authorised list (`network.authorized_targets`) with `scan.authorize`, which asks and only
  takes a target that appears in the user's own words. Public addresses are never scanned otherwise.
Profiles are fixed and gentle: `devices` (ping sweep, -sn), `quick` (top 100 TCP ports), `services` (top 100 + light version
detection) or a short explicit port list. Connect scans only (-sT): no raw packets, no scripts, no OS fingerprinting, no
evasion options, polite timing with a rate cap. Every scan is risk 3 (asks) and audited. Results are untrusted text.
Pakman never installs Nmap: the user installs it from nmap.org if they want this.
"""
from __future__ import annotations

import ipaddress
import os
import re
import shutil
import socket
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

PROFILES = {
    "devices": ["-sn"],
    "quick": ["-sT", "--top-ports", "100"],
    "services": ["-sT", "--top-ports", "100", "-sV", "--version-light"],
}
POLITE = ["-T3", "--max-rate", "200", "--max-retries", "2", "--host-timeout", "90s", "-n", "-oX", "-"]
MAX_ADDRESSES = 256
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_HOST = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)*$", re.I)


class ScopeError(ValueError):
    pass


def find() -> str:
    hit = shutil.which("nmap")
    if hit:
        return hit
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", "")):
        if base:
            cand = Path(base) / "Nmap" / "nmap.exe"
            if cand.is_file():
                return str(cand)
    return ""


def own_networks(runner=None) -> list:
    """This PC's private IPv4 subnets (from the same read-only PowerShell query lan.py uses)."""
    from . import lan, winps
    data = winps.run_json(lan.NEIGHBORS_PS, {"sweep": False}, timeout=40, runner=runner) or {}
    nets = []
    for n in winps.as_list(data.get("nets")):
        try:
            net = ipaddress.ip_network(f"{n['ip']}/{n['prefix']}", strict=False)
        except (ValueError, KeyError, TypeError):
            continue
        if net.is_private and not net.is_loopback and not net.is_link_local:
            nets.append(net)
    return nets


MY_NETWORK = ("my network", "my lan", "the network", "my subnet", "my home network", "the lan", "my wifi", "my wi-fi")


def my_lan(runner=None) -> str:
    """'my network' -> the /24 around this PC's address on its first private network ('' if there isn't exactly one)."""
    from . import lan, winps
    data = winps.run_json(lan.NEIGHBORS_PS, {"sweep": False}, timeout=40, runner=runner) or {}
    cands = []
    for n in winps.as_list(data.get("nets")):
        try:
            ip = ipaddress.ip_address(str(n["ip"]))
            net = ipaddress.ip_network(f"{ip}/{max(int(n['prefix']), 24)}", strict=False)
        except (ValueError, KeyError, TypeError):
            continue
        if ip.is_private and not ip.is_loopback and not ip.is_link_local and str(net) not in cands:
            cands.append(str(net))
    return cands[0] if len(cands) == 1 else ""


def _authorised(cfg) -> list:
    out = []
    for item in (cfg.get("network.authorized_targets", []) if cfg is not None else []) or []:
        try:
            out.append(ipaddress.ip_network(str(item), strict=False))
        except ValueError:
            if _HOST.match(str(item)):
                out.append(str(item).lower())
    return out


def resolve(target: str, lookup=None) -> list:
    """target -> list of ip_address. A CIDR range is expanded only up to MAX_ADDRESSES."""
    t = (target or "").strip().lower()
    if not t:
        raise ScopeError("which host or subnet?")
    try:
        net = ipaddress.ip_network(t, strict=False)
    except ValueError:
        net = None
    if net is not None:
        if net.num_addresses > MAX_ADDRESSES:
            raise ScopeError(f"{t} is {net.num_addresses:,} addresses; I scan at most a /24 (256) at a time")
        return [net.network_address] if net.num_addresses == 1 else list(net.hosts()) or [net.network_address]
    if t == "localhost":
        return [ipaddress.ip_address("127.0.0.1")]
    if not _HOST.match(t):
        raise ScopeError(f"'{target}' isn't an address, subnet or host name")
    try:
        infos = (lookup or socket.getaddrinfo)(t, None)
    except (socket.gaierror, OSError):
        raise ScopeError(f"{t} doesn't resolve") from None
    ips = list(dict.fromkeys(ipaddress.ip_address(i[4][0]) for i in infos))
    if not ips:
        raise ScopeError(f"{t} doesn't resolve")
    return ips


def in_scope(target: str, nets: list, cfg=None, lookup=None) -> tuple[bool, str]:
    try:
        ips = resolve(target, lookup)
    except ScopeError as e:
        return False, str(e)
    auth = _authorised(cfg)
    if str(target).strip().lower() in [a for a in auth if isinstance(a, str)]:
        return True, "on your authorised list"
    reasons = set()
    for ip in ips:
        if ip.is_loopback:
            reasons.add("this PC")
        elif any(ip in n for n in nets) and ip.version == 4:
            reasons.add("your own network")
        elif any(isinstance(a, (ipaddress.IPv4Network, ipaddress.IPv6Network)) and ip.version == a.version and ip in a for a in auth):
            reasons.add("on your authorised list")
        else:
            where = "a public address" if ip.is_global else "not on this PC's own network"
            return False, (f"{ip} is {where}. I only scan this PC, your own network, or targets you've authorised "
                           f"(say 'authorise {target} for scanning' if it's yours or you have written permission)")
    return True, " and ".join(sorted(reasons))


def build_args(exe: str, target: str, profile: str = "quick", ports: str = "") -> list[str]:
    profile = (profile or "quick").strip().lower()
    if ports:
        ports = re.sub(r"\s+", "", ports)
        if not re.fullmatch(r"\d{1,5}(?:-\d{1,5})?(?:,\d{1,5}(?:-\d{1,5})?){0,19}", ports):
            raise ScopeError("ports must look like 22,80,443 or 8000-8100 (at most 20 items)")
        spans = [tuple(map(int, p.split("-"))) if "-" in p else (int(p), int(p)) for p in ports.split(",")]
        if any(not (1 <= a <= b <= 65535) for a, b in spans) or sum(b - a + 1 for a, b in spans) > 1000:
            raise ScopeError("ports must be 1-65535 and at most 1,000 in total")
        mode = ["-sT", "-p", ports] + (["-sV", "--version-light"] if profile == "services" else [])
    elif profile in PROFILES:
        mode = PROFILES[profile]
    else:
        raise ScopeError(f"unknown scan type '{profile}': use devices, quick or services")
    return [exe, *mode, *POLITE, str(target).strip()]


def parse(xml_text: str) -> list[dict]:
    hosts = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return hosts
    for h in root.findall("host"):
        st = h.find("status")
        addr = next((a.get("addr") for a in h.findall("address") if a.get("addrtype") in ("ipv4", "ipv6")), "")
        mac = next((a.get("addr") for a in h.findall("address") if a.get("addrtype") == "mac"), "")
        vendor = next((a.get("vendor", "") for a in h.findall("address") if a.get("addrtype") == "mac"), "")
        names = [n.get("name") for n in h.findall("hostnames/hostname") if n.get("name")]
        ports = []
        for p in h.findall("ports/port"):
            s, svc = p.find("state"), p.find("service")
            if s is None or s.get("state") not in ("open", "open|filtered"):
                continue
            desc = " ".join(x for x in ((svc.get("product", "") if svc is not None else ""),
                                        (svc.get("version", "") if svc is not None else "")) if x)
            ports.append({"port": int(p.get("portid", 0)), "proto": p.get("protocol", "tcp"), "state": s.get("state"),
                          "service": (svc.get("name", "") if svc is not None else "")[:40], "detail": desc[:80]})
        hosts.append({"ip": addr, "up": st is not None and st.get("state") == "up", "mac": mac, "vendor": vendor[:60],
                      "names": names[:3], "ports": ports})
    return hosts


RISKY = {21: "FTP sends passwords in plain text", 23: "Telnet sends everything in plain text",
         445: "Windows file sharing: shouldn't face the internet", 3389: "Remote Desktop: keep it off the internet or behind a VPN",
         5900: "VNC remote control: often weakly protected", 139: "old NetBIOS file sharing", 1900: "UPnP: can open ports on your router"}


def describe(target: str, scope: str, hosts: list[dict], profile: str) -> str:
    up = [h for h in hosts if h["up"]]
    lines = [f"Nmap {profile} scan of {target} ({scope}): {len(up)} host{'s' if len(up) != 1 else ''} up."]
    for h in up[:40]:
        label = h["ip"] + (f" ({', '.join(h['names'])})" if h["names"] else "") + (f" [{h['vendor']}]" if h["vendor"] else "")
        if profile == "devices" and not h["ports"]:
            lines.append(f"  - {label}")
            continue
        if not h["ports"]:
            lines.append(f"  - {label}: no open ports in the scanned set")
            continue
        lines.append(f"  - {label}:")
        for p in h["ports"][:25]:
            note = f" - {RISKY[p['port']]}" if p["port"] in RISKY else ""
            lines.append(f"      {p['port']}/{p['proto']} {p['service'] or '?'}" + (f" ({p['detail']})" if p["detail"] else "") + note)
    if len(up) > 40:
        lines.append(f"  ...and {len(up) - 40} more.")
    lines.append("Open means something answered; it isn't a vulnerability by itself. Close what you don't use.")
    return "\n".join(lines)


def scan(target: str, profile: str = "quick", ports: str = "", cfg=None, audit=None, run=None, nets=None, lookup=None,
         should_stop=None) -> str:
    exe = find() if run is None else (find() or "nmap")
    if not exe:
        return "Nmap isn't installed. If you want port scans of your own devices, install it from nmap.org, then ask again."
    if should_stop and should_stop():
        return "Emergency Stop is on; no scan started."
    nets = own_networks() if nets is None else nets
    if str(target).strip().lower() in MY_NETWORK:
        mine = my_lan() if not nets else (str(nets[0]) if len(nets) == 1 and nets[0].prefixlen >= 24 else "")
        if not mine:
            return "Which network? This PC is on more than one (or one bigger than a /24); name the subnet, e.g. 192.168.1.0/24."
        target = mine
    ok, scope = in_scope(target, nets, cfg, lookup)
    if not ok:
        return f"Not scanning: {scope}."
    # nmap gets the addresses that were checked, not a name that could resolve somewhere else a second time (DNS rebinding);
    # only a host name the user authorised by name is passed as written
    named_ok = str(target).strip().lower() in [a for a in _authorised(cfg) if isinstance(a, str)]
    try:
        ipaddress.ip_network(str(target).strip(), strict=False)
        nmap_target = str(target).strip()
    except ValueError:
        nmap_target = str(target).strip() if named_ok else " ".join(str(ip) for ip in resolve(target, lookup))
    try:
        args = build_args(exe, "x", profile, ports)[:-1] + nmap_target.split()
    except ScopeError as e:
        return f"Not scanning: {e}."
    if audit is not None:
        audit.log("nmap_scan", target=str(target)[:100], profile=profile, ports=ports[:60], scope=scope)
    try:
        if run:
            code, out, err = run(args, 600)
        else:
            p = subprocess.run(args, capture_output=True, text=True, timeout=600, creationflags=_NO_WINDOW)
            code, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return "The scan took longer than 10 minutes, so I stopped it."
    except OSError as e:
        return f"Couldn't start Nmap: {e}"
    hosts = parse(out or "")
    if code != 0 and not hosts:
        return f"Nmap failed (exit {code}): {(err or '').strip()[:200]}"
    return describe(target, scope, hosts, "ports" if ports else profile)


def authorise(cfg, target: str, said: str) -> str:
    t = (target or "").strip().lower()
    if not t:
        return "Which host or subnet should I add?"
    if t not in (said or "").lower():
        raise PermissionError("I only add a scan target when you name it yourself")
    try:
        net = ipaddress.ip_network(t, strict=False)
        if net.num_addresses > MAX_ADDRESSES:
            return f"{t} is too big to authorise ({net.num_addresses:,} addresses); add a /24 or smaller."
        t = str(net) if net.num_addresses > 1 else str(net.network_address)
    except ValueError:
        if not _HOST.match(t):
            return f"'{target}' isn't an address, subnet or host name."
    cur = [str(x) for x in (cfg.get("network.authorized_targets", []) or [])]
    if t in cur:
        return f"{t} is already on your authorised scan list."
    cfg.set("network.authorized_targets", cur + [t])
    return (f"Added {t} to your authorised scan list. Only scan systems you own or have written permission to test. "
            "Say 'remove {t} from my scan list' to take it off.").replace("{t}", t)


def unauthorise(cfg, target: str) -> str:
    t = (target or "").strip().lower()
    cur = [str(x) for x in (cfg.get("network.authorized_targets", []) or [])]
    keep = [x for x in cur if x.lower() != t]
    if keep == cur:
        return f"{t} wasn't on your authorised scan list."
    cfg.set("network.authorized_targets", keep)
    return f"Removed {t} from your authorised scan list."


def authorised_list(cfg) -> str:
    cur = [str(x) for x in (cfg.get("network.authorized_targets", []) or [])]
    base = "Always allowed: this PC and your own private network (up to a /24 at a time)."
    return base + ("\nAlso authorised by you: " + ", ".join(cur) if cur else "\nNothing else is authorised.")
