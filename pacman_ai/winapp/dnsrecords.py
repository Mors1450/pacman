"""DNS records of a domain - A, AAAA, MX, TXT, NS, CNAME, SOA, SRV, CAA (blueprint 427) - through Windows' own resolver
(PowerShell Resolve-DnsName). The name and type reach the script as structured arguments, never inside the script text.
Read-only, and the answer is public data. Your website rules apply: a blocked domain isn't looked up."""
from __future__ import annotations

import re

from . import winps

TYPES = ("A", "AAAA", "MX", "TXT", "NS", "CNAME", "SOA", "SRV", "CAA")
_NAME = re.compile(r"^(?=.{1,253}$)(?!-)[A-Za-z0-9_-]{1,63}(?<!-)(?:\.(?!-)[A-Za-z0-9_-]{1,63}(?<!-))*\.?$")

PS = r"""
$o = @{ok=$true; records=@()}
try {
  $r = Resolve-DnsName -Name ([string]$A.name) -Type ([string]$A.type) -DnsOnly -QuickTimeout -ErrorAction Stop
  foreach ($x in $r) {
    if ($x.Section -ne 'Answer') { continue }
    $v = switch ([string]$x.Type) {
      'A' { $x.IPAddress } 'AAAA' { $x.IPAddress } 'MX' { "$($x.Preference) $($x.NameExchange)" }
      'TXT' { ($x.Strings -join '') } 'NS' { $x.NameHost } 'CNAME' { $x.NameHost }
      'SOA' { "$($x.PrimaryServer) $($x.NameAdministrator) serial $($x.SerialNumber)" }
      'SRV' { "$($x.Priority) $($x.Weight) $($x.Port) $($x.NameTarget)" }
      default { [string]$x.Data }
    }
    $o.records += @{type=[string]$x.Type; name=[string]$x.Name; ttl=[int]$x.TTL; value=[string]$v}
  }
} catch { $o.ok = $false; $o.error = $_.Exception.Message }
$o | ConvertTo-Json -Compress -Depth 5
"""


def clean(domain: str) -> str:
    d = re.sub(r"^[a-z]+://", "", str(domain or "").strip().lower()).split("/")[0].split(":")[0].rstrip(".")
    if not d or not _NAME.match(d) or "." not in d:
        raise ValueError(f"'{domain}' isn't a domain name")
    return d


def lookup(domain: str, kind: str = "all", runner=None) -> dict:
    """{'domain', 'records': [{type, name, ttl, value}], 'errors': {type: message}}"""
    from ..computer import web
    d = clean(domain)
    why = web.domain_verdict(d)
    if why:
        raise ValueError(why)
    kinds = [k for k in TYPES if k not in ("SOA", "SRV")] if str(kind).lower() in ("", "all", "any") else [str(kind).upper()]
    bad = [k for k in kinds if k not in TYPES]
    if bad:
        raise ValueError(f"unknown record type {bad[0]} (use one of {', '.join(TYPES)})")
    recs, errors = [], {}
    for k in kinds:
        r = winps.run_json(PS, {"name": d, "type": k}, timeout=20, runner=runner) or {}
        if r.get("ok"):
            got = r.get("records") or []
            recs += [x for x in (got if isinstance(got, list) else [got]) if isinstance(x, dict)]
        else:
            msg = str(r.get("error") or "no answer")
            if "does not exist" not in msg.lower() and "no records" not in msg.lower():
                errors[k] = msg[:160]
    return {"domain": d, "records": recs, "errors": errors}


def describe(res: dict) -> str:
    recs = res["records"]
    if not recs:
        return f"No DNS records found for {res['domain']}." + (" Errors: " + "; ".join(f"{k}: {v}" for k, v in res["errors"].items()) if res["errors"] else "")
    out = [f"DNS records for {res['domain']} (from Windows' resolver):"]
    for k in TYPES:
        for x in (x for x in recs if x.get("type") == k):
            out.append(f"  {k:5} {x.get('value', '')[:300]}" + (f"  (for {x['name']})" if x.get("name", "").rstrip(".").lower() != res["domain"] else "")
                       + f"  ttl {x.get('ttl', '?')}s")
    if res["errors"]:
        out.append("Couldn't read: " + "; ".join(f"{k} ({v})" for k, v in res["errors"].items()))
    return "\n".join(out)
