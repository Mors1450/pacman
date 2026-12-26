"""'What's on my network?' (blueprint 410-412): devices on YOUR home/office network, with name, IP, MAC and last seen.

Scope is fixed to the private subnet(s) this PC is on - never public addresses, never other networks:
* By default it only READS Windows' neighbour (ARP) table - devices this PC has already talked to. No traffic at all.
* `refresh=True` first pings each address of your own private subnet once (at most a /24, 254 addresses) so quiet devices show
  up too. It's still only your LAN; larger subnets are refused rather than swept.
Names come from your own network (reverse DNS / NetBIOS answered by your router or the device). MAC vendor lookup needs an
online database, so it's not done; randomised ("private") MACs used by phones are recognised from the MAC itself.
Every device is remembered in SQLite (first/last seen, your own nickname), so a NEW device on your network can be pointed out.
Device names are untrusted text from the network: shown, never obeyed."""
from __future__ import annotations

import ipaddress
import socket
import time
from concurrent.futures import ThreadPoolExecutor, wait

NEIGHBORS_PS = r"""
# Not Get-NetIPConfiguration: it throws on some PCs with several virtual adapters (see winapp/netdiag.py)
$nets = foreach ($ad in @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' })) {
  $i = [int]$ad.ifIndex
  $gw = @(Get-NetRoute -InterfaceIndex $i -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)
  if (-not $gw.Count) { continue }
  foreach ($a in @(Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
    @{ alias = [string]$ad.Name; index = $i; ip = [string]$a.IPAddress; prefix = [int]$a.PrefixLength;
       gateway = [string]$gw[0].NextHop; mac = [string]$ad.MacAddress } } }
if ($A.sweep) {
  foreach ($n in @($nets)) { if ($n.prefix -ge 24) {
    $base = $n.ip.Substring(0, $n.ip.LastIndexOf('.') + 1)
    $tasks = foreach ($i in 1..254) { (New-Object System.Net.NetworkInformation.Ping).SendPingAsync($base + $i, 500) }
    try { [void][System.Threading.Tasks.Task]::WaitAll([System.Threading.Tasks.Task[]]$tasks, 6000) } catch { } } }
}
$idx = @($nets | ForEach-Object { $_.index })
$nb = @(Get-NetNeighbor -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $idx -contains $_.InterfaceIndex -and
        @('Reachable','Stale','Delay','Probe','Permanent') -contains [string]$_.State } | ForEach-Object {
        @{ ip = [string]$_.IPAddress; mac = [string]$_.LinkLayerAddress; state = [string]$_.State; index = [int]$_.InterfaceIndex } })
@{ nets = @($nets); neighbors = $nb } | ConvertTo-Json -Compress -Depth 4
"""


def norm_mac(mac: str) -> str:
    h = "".join(c for c in str(mac or "").lower() if c in "0123456789abcdef")
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)) if len(h) == 12 else ""


def random_mac(mac: str) -> bool:
    """Locally administered bit set = a randomised 'private Wi-Fi address' (phones, tablets, some laptops)."""
    m = norm_mac(mac)
    return bool(m) and bool(int(m[:2], 16) & 0x02)


def in_scope(ip: str, nets: list[dict]) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if not a.is_private or a.is_multicast or a.is_loopback or a.is_link_local:
        return False
    for n in nets:
        try:
            net = ipaddress.ip_network(f"{n['ip']}/{n['prefix']}", strict=False)
        except (ValueError, KeyError):
            continue
        if a in net and a not in (net.network_address, net.broadcast_address):
            return True
    return False


def devices(data: dict) -> list[dict]:
    """Neighbours on our own private subnets (pure): [{'ip','mac','router','random','self'}], no duplicates, sorted by IP."""
    nets = [n for n in (data.get("nets") or []) if isinstance(n, dict)]
    gws = {n.get("gateway") for n in nets}
    out, seen = [], set()
    for n in nets:                                           # this PC itself
        mac = norm_mac(n.get("mac", ""))
        if n.get("ip") and n["ip"] not in seen:
            seen.add(n["ip"])
            out.append({"ip": n["ip"], "mac": mac, "router": False, "random": random_mac(mac), "self": True})
    for d in data.get("neighbors") or []:
        ip, mac = str(d.get("ip") or ""), norm_mac(d.get("mac", ""))
        if ip in seen or not mac or mac in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00") or not in_scope(ip, nets):
            continue
        seen.add(ip)
        out.append({"ip": ip, "mac": mac, "router": ip in gws, "random": random_mac(mac), "self": False})
    return sorted(out, key=lambda d: ipaddress.ip_address(d["ip"]))


def resolve_names(ips: list[str], timeout: float = 4.0, lookup=None) -> dict[str, str]:
    lookup = lookup or (lambda ip: socket.gethostbyaddr(ip)[0])
    names: dict[str, str] = {}
    pool = ThreadPoolExecutor(max_workers=16)
    futs = {pool.submit(lookup, ip): ip for ip in ips}
    done, _ = wait(futs, timeout=timeout)
    for f in done:
        try:
            n = str(f.result() or "").strip()
        except (OSError, UnicodeError):
            continue
        if n and n != futs[f]:
            names[futs[f]] = "".join(c for c in n if c.isprintable())[:63]
    pool.shutdown(wait=False, cancel_futures=True)
    return names


class LanBook:
    """Remembered devices: first/last seen and the user's nickname, keyed by MAC."""

    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS lan_devices(mac TEXT PRIMARY KEY, ip TEXT, name TEXT, nickname TEXT, "
                  "first_seen REAL, last_seen REAL)")

    def merge(self, found: list[dict], names: dict[str, str], now: float | None = None) -> list[dict]:
        now = now or time.time()
        first_scan = self.db.one("SELECT COUNT(*) AS c FROM lan_devices")["c"] == 0
        rows = []
        for d in found:
            name = names.get(d["ip"], "")
            old = self.db.one("SELECT * FROM lan_devices WHERE mac=?", (d["mac"],)) if d["mac"] else None
            if old:
                self.db.run("UPDATE lan_devices SET ip=?, name=COALESCE(NULLIF(?, ''), name), last_seen=? WHERE mac=?", (d["ip"], name, now, d["mac"]))
            elif d["mac"]:
                self.db.run("INSERT INTO lan_devices(mac,ip,name,nickname,first_seen,last_seen) VALUES(?,?,?,?,?,?)",
                            (d["mac"], d["ip"], name, "", now, now))
            rows.append(dict(d, name=name or (old["name"] if old else ""), nickname=(old["nickname"] if old else ""),
                             new=(old is None and not first_scan and not d["self"]),
                             first_seen=(old["first_seen"] if old else now)))
        return rows

    def nickname(self, who: str, nick: str) -> str:
        who = str(who or "").strip()
        row = (self.db.one("SELECT * FROM lan_devices WHERE ip=? ORDER BY last_seen DESC LIMIT 1", (who,))
               or self.db.one("SELECT * FROM lan_devices WHERE mac=?", (norm_mac(who),))
               or self.db.one("SELECT * FROM lan_devices WHERE lower(name)=lower(?) OR lower(nickname)=lower(?)", (who, who)))
        if not row:
            return f"I haven't seen a device '{who}' on your network. Say 'what's on my network' first."
        nick = " ".join(str(nick or "").split())[:40]
        self.db.run("UPDATE lan_devices SET nickname=? WHERE mac=?", (nick, row["mac"]))
        return f"OK, {row['ip']} ({row['mac']}) is now called '{nick}'." if nick else f"Removed the nickname from {row['ip']}."


def describe(rows: list[dict], swept: bool) -> str:
    if not rows:
        return "I couldn't find your home network (no connected adapter with a router)."
    others = [r for r in rows if not r["self"]]
    lines = [f"{len(others)} other device(s) on your network" + ("" if swept else " that this PC has talked to recently - say 'scan my network' to find quiet ones too") + ":"]
    for r in rows:
        label = r["nickname"] or r["name"] or ("your router" if r["router"] else "this PC" if r["self"] else "unknown device")
        tags = [t for t, on in (("router", r["router"]), ("this PC", r["self"]), ("private/random MAC, usually a phone or tablet", r["random"]),
                                ("NEW - first time seen", r.get("new"))) if on]
        lines.append(f"- {r['ip']:<15} {label}  [{r['mac'] or 'no MAC'}]" + (f"  ({'; '.join(tags)})" if tags else ""))
    if any(r.get("new") for r in rows):
        lines.append("A NEW device joined since last time. If you don't recognise it, change your Wi-Fi password in the router's settings.")
    lines.append("Name one with: call 192.168.1.23 Living room TV")
    return "\n".join(lines)


def read(app, refresh: bool = False, runner=None, lookup=None) -> tuple[list[dict], list[dict], bool]:
    """(devices, this PC's networks, swept). Reads the neighbour table; refresh also pings your own /24 first."""
    from . import winps
    data = winps.run_json(NEIGHBORS_PS, {"sweep": bool(refresh)}, timeout=60, runner=runner) or {}
    data = {"nets": winps.as_list(data.get("nets")), "neighbors": winps.as_list(data.get("neighbors"))}
    if refresh and data["nets"] and not any(int(n.get("prefix") or 0) >= 24 for n in data["nets"]):
        refresh = False                                     # bigger than a /24: not swept (scope rule)
    found = devices(data)
    names = resolve_names([d["ip"] for d in found if not d["self"]], lookup=lookup)
    rows = LanBook(app.db).merge(found, names)
    app.audit.log("lan_scan", devices=len(rows), swept=bool(refresh))
    return rows, data["nets"], bool(refresh)


def scan(app, refresh: bool = False, runner=None, lookup=None) -> str:
    rows, _nets, swept = read(app, refresh, runner, lookup)
    return describe(rows, swept)


def map_data(app, refresh: bool = False, runner=None, lookup=None) -> dict:
    """Blueprint 413/434: the topology of YOUR network for the map: internet -> router -> devices, this PC marked.
    Names are untrusted text from the network; the page shows them with textContent only."""
    rows, nets, swept = read(app, refresh, runner, lookup)
    gateways = sorted({str(n.get("gateway") or "") for n in nets if n.get("gateway")})
    out = []
    for r in rows:
        out.append({"ip": r["ip"], "mac": r.get("mac", ""), "name": str(r.get("name") or "")[:63],
                    "nickname": str(r.get("nickname") or "")[:40], "router": bool(r.get("router")), "self": bool(r.get("self")),
                    "random": bool(r.get("random")), "new": bool(r.get("new")),
                    "first_seen": float(r.get("first_seen") or 0)})
    return {"devices": out, "gateways": gateways, "swept": swept,
            "networks": [f"{n.get('ip')}/{n.get('prefix')}" + (f" on {n.get('alias')}" if n.get("alias") else "") for n in nets]}
