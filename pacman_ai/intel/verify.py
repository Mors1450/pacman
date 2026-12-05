"""Source verification: transparent, explainable reliability scoring for web sources, plus a citation-support
check that shows which claims in a report rest on one source versus several independent ones."""
from __future__ import annotations

import re
import urllib.parse

REPUTABLE = {
    "wikipedia.org": 12, "reuters.com": 20, "apnews.com": 20, "bbc.com": 16, "bbc.co.uk": 16, "nature.com": 22,
    "science.org": 22, "nih.gov": 25, "who.int": 22, "arxiv.org": 14, "python.org": 18, "kernel.org": 22,
    "debian.org": 18, "kali.org": 18, "mozilla.org": 15, "owasp.org": 20, "nist.gov": 25, "cisa.gov": 25,
    "mitre.org": 20, "ietf.org": 20, "w3.org": 20, "ieee.org": 20, "acm.org": 20, "cve.org": 22, "github.com": 8,
    "stackoverflow.com": 8, "nytimes.com": 14, "theguardian.com": 14, "economist.com": 14, "ncbi.nlm.nih.gov": 25,
    "docs.python.org": 20, "developer.mozilla.org": 20, "microsoft.com": 10, "ubuntu.com": 14, "gnu.org": 18,
    "openssl.org": 18, "nasa.gov": 25, "cdc.gov": 25, "europa.eu": 20, "un.org": 18,
}
SKETCHY_TLD = (".xyz", ".top", ".click", ".buzz", ".loan", ".work", ".gq", ".tk", ".ml", ".cf", ".icu", ".monster")
PROMO = re.compile(r"buy now|limited time|click here|sponsored|act now|subscribe now|100% free|miracle|you won't believe|"
                   r"shocking|doctors hate|make money fast", re.I)
YEAR = re.compile(r"\b(19|20)\d{2}\b")


def host_of(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")


def _suffix_match(host: str, table: dict) -> tuple[str, int] | None:
    for dom, pts in table.items():
        if host == dom or host.endswith("." + dom):
            return dom, pts
    return None


def score_source(url: str, title: str, text: str, meta: dict | None = None, now_year: int | None = None) -> dict:
    import datetime
    meta = meta or {}
    now_year = now_year or datetime.date.today().year
    host = host_of(url)
    score, reasons = 50, []

    def add(pts, why):
        nonlocal score
        score += pts
        reasons.append(f"{'+' if pts >= 0 else ''}{pts} {why}")

    if url.startswith("https://"):
        add(6, "uses HTTPS")
    else:
        add(-10, "no HTTPS")
    if re.fullmatch(r"[\d.]+", host):
        add(-15, "bare IP address instead of a domain")
    if host.endswith((".gov", ".mil")) or ".gov." in host:
        add(25, "government domain")
    elif host.endswith(".edu") or ".edu." in host or ".ac." in host:
        add(20, "academic institution")
    hit = _suffix_match(host, REPUTABLE)
    if hit:
        add(hit[1], f"well-established source ({hit[0]})")
    if host.endswith(SKETCHY_TLD):
        add(-12, "domain ending commonly used for spam")
    if meta.get("author") or meta.get("article:author"):
        add(6, "named author")
    published = meta.get("article:published_time") or meta.get("date") or ""
    years = [int(m.group(0)) for m in YEAR.finditer(published)] or []
    if published:
        add(5, "has a publication date")
        if years and now_year - years[0] > 4:
            add(-5, f"older content ({years[0]}) - may be outdated")
    n = len(text)
    if n < 400:
        add(-15, "very little text")
    elif n > 2500:
        add(5, "substantial content")
    promo = len(PROMO.findall(title + " " + text[:3000]))
    if promo:
        add(-min(15, 5 * promo), "promotional / clickbait language")
    if text[:3000].count("!") > 8:
        add(-5, "excessive exclamation marks")
    score = max(0, min(100, score))
    return {"url": url, "host": host, "score": score, "tier": "high" if score >= 70 else ("medium" if score >= 45 else "low"),
            "reasons": reasons}


def citation_support(report: str, sources: list[dict]) -> dict:
    """sources: [{'n': 1, 'url': ...}]. Counts report sentences by how many independent domains back them."""
    dom = {s["n"]: host_of(s["url"]) for s in sources}
    multi = single = uncited = 0
    weak = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", report):
        s = sent.strip()
        if len(s) < 40 or s.startswith(("#", "|", "-" * 3)):
            continue
        cites = {int(n) for grp in re.findall(r"\[([\d,\s]+)\]", s) for n in re.findall(r"\d+", grp)}
        domains = {dom[c] for c in cites if c in dom}
        if len(domains) >= 2:
            multi += 1
        elif len(domains) == 1:
            single += 1
            weak.append(s[:140])
        elif re.search(r"\d|\b(is|are|was|were|has|have)\b", s):
            uncited += 1
    total = multi + single + uncited
    return {"multi_source": multi, "single_source": single, "uncited": uncited, "total": total, "single_examples": weak[:3]}


def format_sources(scored: list[dict]) -> str:
    lines = []
    for s in scored:
        lines.append(f"[{s['n']}] {s['host']}  reliability {s['score']}/100 ({s['tier']})")
        lines.append(f"     {s['url']}")
        if s["reasons"]:
            lines.append("     " + "; ".join(s["reasons"][:4]))
    return "\n".join(lines)
