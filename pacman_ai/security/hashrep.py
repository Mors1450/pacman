"""File-hash reputation from approved public services (blueprint 425).

Only the file's hash leaves the PC: never the file, its name or its folder.
* CIRCL hashlookup (hashlookup.circl.lu, no key): a known-GOOD database built from NSRL and software repositories. A hit
  means "this exact file shipped with known software"; a miss means nothing either way.
* VirusTotal (only if the user put a `virustotal_api_key` in the Vault): how many antivirus engines flag the hash, plus the
  name VirusTotal knows it by.
The verdict never turns "unknown" into "safe", and a single engine's detection is called out as a possible false
positive.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

CIRCL = "https://hashlookup.circl.lu/lookup/{kind}/{digest}"
VT = "https://www.virustotal.com/api/v3/files/{digest}"
_KIND = {32: "md5", 40: "sha1", 64: "sha256"}


class RepError(Exception):
    pass


def _http_json(url: str, headers: dict | None = None, timeout: float = 15.0) -> tuple[int, dict]:
    """(status, json). 404 is a normal answer (not listed). Public hosts only; redirects re-checked."""
    from pacman_ai.computer.web import UA, WebError, _Redirect, check_url
    try:
        check_url(url)
    except WebError as e:
        raise RepError(str(e)) from None
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.build_opener(_Redirect).open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read(1_000_000).decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, {}
        if e.code in (401, 403):
            raise RepError("the service refused the API key (check it in the Vault)") from None
        if e.code == 429:
            raise RepError("rate-limited; the free tier allows a few lookups a minute") from None
        raise RepError(f"HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RepError(f"couldn't reach the service: {e}") from None


def normalise(digest: str) -> tuple[str, str]:
    d = re.sub(r"\s+", "", digest or "").lower()
    if not re.fullmatch(r"[0-9a-f]+", d) or len(d) not in _KIND:
        raise RepError("that isn't an MD5, SHA-1 or SHA-256 hash")
    return _KIND[len(d)], d


def circl(digest: str, http=None) -> dict:
    kind, d = normalise(digest)
    status, data = (http or _http_json)(CIRCL.format(kind=kind, digest=d), None)
    if status == 404 or not data:
        return {"service": "CIRCL hashlookup", "listed": False}
    name = data.get("FileName") or data.get("filename") or ""
    product = data.get("ProductName") or ""
    if isinstance(data.get("parents"), list) and data["parents"] and not product:
        product = data["parents"][0].get("ProductName", "") if isinstance(data["parents"][0], dict) else ""
    return {"service": "CIRCL hashlookup", "listed": True, "name": str(name)[:120], "product": str(product)[:120],
            "source": str(data.get("source") or data.get("db") or "")[:60],
            "trust": data.get("hashlookup:trust")}


def virustotal(digest: str, key: str, http=None) -> dict:
    _kind, d = normalise(digest)
    status, data = (http or _http_json)(VT.format(digest=d), {"x-apikey": key})
    if status == 404 or not data:
        return {"service": "VirusTotal", "known": False}
    attrs = (data.get("data") or {}).get("attributes") or {}
    stats = attrs.get("last_analysis_stats") or {}
    malicious, suspicious = int(stats.get("malicious", 0)), int(stats.get("suspicious", 0))
    engines = sum(int(v) for k, v in stats.items() if k in ("malicious", "suspicious", "harmless", "undetected"))
    flagged = sorted(n for n, r in (attrs.get("last_analysis_results") or {}).items()
                     if isinstance(r, dict) and r.get("category") == "malicious")[:5]
    return {"service": "VirusTotal", "known": True, "malicious": malicious, "suspicious": suspicious, "engines": engines,
            "name": str(attrs.get("meaningful_name", ""))[:120], "label":
                str(((attrs.get("popular_threat_classification") or {}).get("suggested_threat_label")) or "")[:80],
            "flagged_by": flagged, "last_analysis": attrs.get("last_analysis_date")}


def verdict(results: list[dict]) -> str:
    vt = next((r for r in results if r.get("service") == "VirusTotal" and r.get("known")), None)
    good = next((r for r in results if r.get("service") == "CIRCL hashlookup" and r.get("listed")), None)
    if vt and vt["malicious"] >= 3:
        return "LIKELY MALICIOUS: several antivirus engines flag this exact file. Don't open it; delete it or quarantine it."
    if vt and (vt["malicious"] or vt["suspicious"]):
        n = vt["malicious"] + vt["suspicious"]
        return (f"CAUTION: {n} engine{'s' if n != 1 else ''} flag{'' if n != 1 else 's'} it. One or two detections are often "
                "false positives, but don't run it unless you trust where it came from.")
    if good:
        return "KNOWN GOOD: this exact file is in a database of files shipped with known software."
    if vt:
        return f"No engine flags it ({vt['engines']} checked). That's reassuring, not proof: brand-new malware can be missed."
    return "UNKNOWN: no service has a record either way. That is NOT the same as safe; check where it came from and who signed it."


def check(target: str, vault=None, http=None) -> str:
    target = (target or "").strip().strip('"')
    from pathlib import Path
    from pacman_ai.paths import user_path
    p = user_path(target) if target else None
    if p is not None and not re.fullmatch(r"[0-9a-fA-F]+", target):       # all-hex input is a (maybe mistyped) hash
        if not p.is_file():
            return f"There's no file at {p}, and that isn't a hash either."
        from pacman_ai.winapp.filecheck import sha256
        digest, label = sha256(str(p)), Path(p).name
    else:
        try:
            normalise(target)
        except RepError as e:
            return str(e)[:1].upper() + str(e)[1:] + "."
        digest, label = target.lower(), "that hash"
    results, problems = [], []
    try:
        results.append(circl(digest, http))
    except RepError as e:
        problems.append(f"CIRCL hashlookup: {e}")
    key = vault.get("virustotal_api_key") if vault is not None else ""
    if key:
        try:
            results.append(virustotal(digest, key, http))
        except RepError as e:
            problems.append(f"VirusTotal: {e}")
    lines = [f"Reputation for {label} (SHA-256 {digest[:16]}...)" if len(digest) == 64 else f"Reputation for {label}"]
    for r in results:
        if r["service"] == "CIRCL hashlookup":
            lines.append("  CIRCL known-good list: " + (f"listed as {r['name'] or 'a known file'}"
                                                         + (f" from {r['product']}" if r["product"] else "") if r["listed"]
                                                         else "not listed (most files aren't)"))
        else:
            if not r["known"]:
                lines.append("  VirusTotal: has never seen this file")
            else:
                s = f"  VirusTotal: {r['malicious']} of {r['engines']} engines say malicious, {r['suspicious']} suspicious"
                if r["label"]:
                    s += f" ({r['label']})"
                if r["flagged_by"]:
                    s += "; flagged by " + ", ".join(r["flagged_by"])
                lines.append(s)
    if not key:
        lines.append("  VirusTotal: not checked (add a free API key to the Vault as virustotal_api_key to include it)")
    lines += [f"  {p}" for p in problems]
    if results:
        lines.append(verdict(results))
    else:
        lines.append("No service answered, so I can't say anything about this file's reputation.")
    lines.append("Only the hash was sent; the file stayed on this PC.")
    return "\n".join(lines)
