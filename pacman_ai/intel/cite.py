"""Citations for research assignments (blueprint 377): APA 7, MLA 9 or Harvard, built from what the page itself says.

The page's own metadata is read: scholarly `citation_*` tags, OpenGraph and article tags, JSON-LD, and `<title>`. Anything the
page doesn't give (often the author or the date) is NOT invented. The citation shows a clear gap such as "n.d." or "(no author
found)", and the reply lists what to check. Page text is data: only metadata fields are used.
"""
from __future__ import annotations

import html
import json
import re
import time
from urllib.parse import urlsplit

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def _meta(page: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for tag in re.findall(r"<meta\b[^>]*>", page, re.I):
        name = re.search(r"\b(?:name|property|itemprop)\s*=\s*[\"']([^\"']+)[\"']", tag, re.I)
        content = re.search(r"\bcontent\s*=\s*[\"']([^\"']*)[\"']", tag, re.I)
        if name and content and content.group(1).strip():
            out.setdefault(name.group(1).strip().lower(), []).append(html.unescape(content.group(1).strip()))
    return out


def _jsonld(page: str) -> dict:
    for block in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", page, re.I | re.S)[:5]:
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        for d in (data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []):
            if isinstance(d, dict) and str(d.get("@type", "")).lower() in ("article", "newsarticle", "blogposting", "scholarlyarticle", "webpage", "report"):
                return d
    return {}


def metadata(page: str, url: str) -> dict:
    """{title, authors[], date (YYYY, YYYY-MM or YYYY-MM-DD), site, url}: '' / [] where the page doesn't say."""
    m, ld = _meta(page or ""), _jsonld(page or "")
    first = lambda *keys: next((m[k][0] for k in keys if m.get(k)), "")   # noqa: E731
    title = first("citation_title", "dc.title", "og:title", "twitter:title") or str(ld.get("headline") or "")
    if not title:
        t = re.search(r"<title[^>]*>(.*?)</title>", page or "", re.I | re.S)
        title = html.unescape(re.sub(r"\s+", " ", t.group(1))).strip() if t else ""
    authors = m.get("citation_author") or m.get("dc.creator") or m.get("author") or m.get("article:author") or []
    if not authors and ld.get("author"):
        a = ld["author"]
        authors = [x.get("name", "") if isinstance(x, dict) else str(x) for x in (a if isinstance(a, list) else [a])]
    authors = [a for a in (re.sub(r"\s+", " ", x).strip() for x in authors) if a and not a.startswith("http")][:6]
    date = first("citation_publication_date", "citation_date", "dc.date", "article:published_time", "datepublished", "date") or str(ld.get("datePublished") or "")
    d = re.match(r"(\d{4})(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?)?", date.strip())
    date = "-".join(x for x in (d.group(1), (d.group(2) or "").zfill(2) if d.group(2) else "", (d.group(3) or "").zfill(2) if d.group(3) else "") if x) if d else ""
    site = first("og:site_name", "citation_journal_title", "application-name") or (urlsplit(url).hostname or "").removeprefix("www.")
    title = re.sub(r"\s*[|\u2013\u2014-]\s*" + re.escape(site) + r"\s*$", "", title, flags=re.I) if site else title
    return {"title": title[:300], "authors": authors, "date": date, "site": site[:120], "url": url}


def _last_first(name: str) -> tuple[str, str]:
    if "," in name:
        last, first = [x.strip() for x in name.split(",", 1)]
        return last, first
    parts = name.split()
    return (parts[-1], " ".join(parts[:-1])) if len(parts) > 1 else (name, "")


def _initials(first: str) -> str:
    return " ".join(f"{p[0]}." for p in re.split(r"[\s-]+", first) if p)


def _date_parts(date: str):
    parts = date.split("-") if date else []
    y = parts[0] if parts else ""
    mo = MONTHS[int(parts[1]) - 1] if len(parts) > 1 and 1 <= int(parts[1]) <= 12 else ""
    day = str(int(parts[2])) if len(parts) > 2 else ""
    return y, mo, day


def render(meta: dict, style: str = "apa", accessed: float | None = None) -> str:
    style = (style or "apa").lower()
    accessed = time.time() if accessed is None else accessed
    acc = time.localtime(accessed)
    y, mo, day = _date_parts(meta["date"])
    title, site, url, authors = meta["title"] or "(no title found)", meta["site"], meta["url"], meta["authors"]
    if style.startswith("mla"):
        if authors:
            last, first = _last_first(authors[0])
            who = (f"{last}, {first}" + (", et al" if len(authors) > 2 else (f", and {authors[1]}" if len(authors) == 2 else ""))).rstrip(".") + ". "
        else:
            who = ""
        when = " ".join(x for x in (day, mo[:3] + ("." if mo and len(mo) > 3 else "") if mo else "", y) if x)
        return (f"{who}\u201c{title}.\u201d {site}, " + (f"{when}, " if when else "") + f"{url}. "
                f"Accessed {acc.tm_mday} {MONTHS[acc.tm_mon - 1][:3]}. {acc.tm_year}.").replace("May.", "May")
    if style.startswith("harv"):
        who = ", ".join(_last_first(a)[0] + (", " + _initials(_last_first(a)[1]) if _last_first(a)[1] else "") for a in authors[:3]) if authors else site
        return (f"{who} ({y or 'n.d.'}) {title}. {site}. Available at: {url} "
                f"(Accessed: {acc.tm_mday} {MONTHS[acc.tm_mon - 1]} {acc.tm_year}).")
    # APA 7
    if authors:
        names = [_last_first(a)[0] + (", " + _initials(_last_first(a)[1]) if _last_first(a)[1] else "") for a in authors[:20]]
        who = names[0] if len(names) == 1 else ", ".join(names[:-1]) + ", & " + names[-1]
        head = f"{who} ({', '.join(x for x in (y, ' '.join(z for z in (mo, day) if z)) if x) or 'n.d.'}). {title}."
    else:
        head = f"{title}. ({', '.join(x for x in (y, ' '.join(z for z in (mo, day) if z)) if x) or 'n.d.'})."
    return f"{head} {site}. {url}"


def cite(url: str, style: str = "apa", fetch=None) -> str:
    if fetch is None:
        from ..computer.web import fetch
    final, status, _headers, body = fetch(url)
    meta = metadata(body, final or url)
    text = render(meta, style)
    gaps = [label for label, ok in (("author", meta["authors"]), ("date", meta["date"]), ("title", meta["title"])) if not ok]
    s = (style or "apa").lower()
    label = "MLA 9" if s.startswith("mla") else "Harvard" if s.startswith("harv") else "APA 7"
    out = [f"{label}:", text]
    if gaps:
        out.append("The page doesn't show the " + " or ".join(gaps) + " - check the page itself and add it if you can find it"
                   + (" (APA uses 'n.d.' for no date)." if "date" in gaps else "."))
    return "\n".join(out)
