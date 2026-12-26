"""Safe web access: fetches pages with an SSRF guard (public hosts only, redirects re-checked), converts HTML
to clean text, and runs web searches (DuckDuckGo HTML, a SearXNG instance, or Brave with a vault key)."""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0 Pakman/2.0"
MAX_BYTES = 2_500_000


class WebError(Exception):
    pass


def is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    return True


# Your own website rules (blueprint 158): web.blocked_domains = never go there; web.only_domains = if set, ONLY these.
# Applied here, so page reads (web.fetch and everything built on it), redirects, Pakman's own browser (browser.go) and
# opening a link in your browser (browser.open) all obey them. The app sets the provider; it reads the live settings.
rules_provider = None


def _domains(value) -> list[str]:
    items = value if isinstance(value, (list, tuple)) else re.split(r"[\s,;]+", str(value or ""))
    out = []
    for d in items:
        d = str(d).strip().lower().lstrip("*.").rstrip(".")
        d = re.sub(r"^https?://", "", d).split("/")[0]
        if d and d not in out:
            out.append(d)
    return out


def _under(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def domain_verdict(host: str) -> str:
    """'' if your rules allow this host, otherwise the reason (naming the rule)."""
    if rules_provider is None:
        return ""
    try:
        blocked, only = rules_provider()
    except Exception:  # noqa: BLE001 - unreadable settings: no extra rules (the built-in checks still apply)
        return ""
    host = str(host or "").lower().rstrip(".")
    for d in _domains(blocked):
        if _under(host, d):
            return f"blocked by your website rules: {d} is on your blocked list"
    allowed = _domains(only)
    if allowed and not any(_under(host, d) for d in allowed):
        return f"blocked by your website rules: {host} isn't on your only-these-sites list"
    return ""


def check_url(url: str, allow_private: bool = False) -> str:
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise WebError(f"only http(s) URLs are allowed: {url}")
    why = domain_verdict(p.hostname)                      # your rules first: refused without even a DNS lookup
    if why:
        raise WebError(why)
    if not allow_private and not is_public_host(p.hostname):
        raise WebError(f"blocked: {p.hostname} is not a public internet host (local/private addresses are off-limits)")
    return url


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, timeout: float = 15, allow_private: bool = False) -> tuple[str, int, dict, str]:
    """Returns (final_url, status, headers, body_text)."""
    check_url(url, allow_private)
    opener = urllib.request.build_opener(_Redirect)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
                                                "Accept-Language": "en"})
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(MAX_BYTES)
            ctype = r.headers.get("Content-Type", "")
            charset = (re.search(r"charset=([\w-]+)", ctype) or [None, "utf-8"])[1]
            if "html" not in ctype and "text" not in ctype and "json" not in ctype and "xml" not in ctype:
                raise WebError(f"not a text page ({ctype or 'unknown type'})")
            return r.geturl(), r.status, dict(r.headers), raw.decode(charset, errors="replace")
    except urllib.error.HTTPError as e:
        raise WebError(f"HTTP {e.code} for {url}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise WebError(f"could not reach {url}: {e}") from e


def _safe_name(name: str) -> str:
    name = re.sub(r"[^\w.+-]+", "_", urllib.parse.unquote(name.split("/")[-1].split("\\")[-1])).strip("._")
    return name[:120]


def mark_of_the_web(path: str, url: str) -> bool:
    """Tag a downloaded file as coming from the internet, as browsers do (NTFS Zone.Identifier stream, ZoneId 3). SmartScreen
    then checks it before it runs, and Office opens it in Protected View. The query string and fragment are left out of HostUrl
    because they can carry tokens. Returns False where there is no NTFS stream (a FAT/exFAT USB drive): the file stays
    non-executable and the download is reported as untrusted either way."""
    import os
    if os.name != "nt":
        return False
    p = urllib.parse.urlsplit(url)
    host_url = urllib.parse.urlunsplit((p.scheme, p.netloc.rsplit("@", 1)[-1], p.path, "", ""))
    try:
        with open(path + ":Zone.Identifier", "w", encoding="utf-8", newline="\r\n") as f:
            f.write(f"[ZoneTransfer]\nZoneId=3\nHostUrl={host_url}\n")
        return True
    except OSError:
        return False


def download(url: str, dest_dir: str, filename: str = "", max_bytes: int = 200 * 1024 * 1024, timeout: float = 30, allow_private: bool = False) -> dict:
    """Stream a file to disk safely: public hosts only (redirects re-checked), size cap, sanitized name, never overwrites, no exec bit.
    Returns {path, size, sha256, ctype, url}."""
    import hashlib
    import mimetypes
    import os
    check_url(url, allow_private)
    opener = urllib.request.build_opener(_Redirect)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    os.makedirs(dest_dir, exist_ok=True)
    tmp = None
    try:
        with opener.open(req, timeout=timeout) as r:
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            try:
                total = int(r.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            if total > max_bytes:
                raise WebError(f"file is {total / 1e6:.0f} MB, over the {max_bytes / 1e6:.0f} MB limit (raise downloads.max_mb)")
            name = _safe_name(filename) if filename else ""
            if not name:
                m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', r.headers.get("Content-Disposition") or "")
                name = _safe_name(m.group(1)) if m else _safe_name(urllib.parse.urlparse(r.geturl()).path)
            name = name or "download"
            if "." not in name:
                name += mimetypes.guess_extension(ctype) or ""
            base, ext = os.path.splitext(name)
            dest, i = os.path.join(dest_dir, name), 1
            while os.path.exists(dest):
                dest, i = os.path.join(dest_dir, f"{base}-{i}{ext}"), i + 1
            tmp = dest + ".part"
            h, size = hashlib.sha256(), 0
            with open(tmp, "wb") as f:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise WebError(f"download went over the {max_bytes / 1e6:.0f} MB limit and was stopped")
                    h.update(chunk)
                    f.write(chunk)
            os.chmod(tmp, 0o644)                                  # never executable
            os.replace(tmp, dest)
            tmp = None
            mark_of_the_web(dest, r.geturl())
            return {"path": dest, "size": size, "sha256": h.hexdigest(), "ctype": ctype, "url": r.geturl()}
    except urllib.error.HTTPError as e:
        raise WebError(f"HTTP {e.code} for {url}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise WebError(f"download failed: {e}") from e
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


def commons_images(query: str, n: int = 5, timeout: float = 15) -> list[dict]:
    """Free-to-use images from Wikimedia Commons, with licence and author (a reliable, ad-free image source)."""
    q = urllib.parse.urlencode({"action": "query", "generator": "search", "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": 6, "gsrlimit": max(1, min(int(n), 10)),
                                "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 1200, "format": "json"})
    _, status, _, body = fetch("https://commons.wikimedia.org/w/api.php?" + q, timeout)
    try:
        pages = (json.loads(body).get("query") or {}).get("pages") or {}
    except ValueError:
        raise WebError("unexpected reply from Wikimedia Commons")
    out = []
    for p in sorted(pages.values(), key=lambda x: x.get("index", 0)):
        info = (p.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        url = info.get("thumburl") or info.get("url")
        if url:
            out.append({"title": p.get("title", "").replace("File:", ""), "url": url, "page": info.get("descriptionurl", ""),
                        "license": (meta.get("LicenseShortName") or {}).get("value", "check the page"),
                        "author": re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", ""))[:80]})
    return out


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "iframe"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.meta: dict[str, str] = {}
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key in ("author", "article:published_time", "date", "article:author", "og:site_name", "description", "og:title"):
                self.meta[key] = a.get("content", "")
        if tag in self.SKIP:
            self._skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip and data.strip():
            self.parts.append(data)


def html_to_text(raw: str) -> tuple[str, str, dict]:
    """Returns (title, text, meta)."""
    if "<" not in raw[:2000]:
        return "", raw.strip(), {}
    p = _TextExtractor()
    try:
        p.feed(raw)
    except Exception:
        pass
    text = "".join(p.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return html.unescape(p.title).strip(), text, p.meta


# ------------------------------------------------------------------ search

def _ddg(query: str, n: int, timeout: float) -> list[dict]:
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    _, _, _, page = fetch(url, timeout)
    return parse_ddg(page)[:n]


def _ddg_lite(query: str, n: int, timeout: float) -> list[dict]:
    _, _, _, page = fetch("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query}), timeout)
    return parse_ddg_lite(page)[:n]


def _unwrap(href: str) -> str:
    href = html.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    q = urllib.parse.urlparse(href)
    host = q.hostname or ""
    if "duckduckgo.com" in host and "uddg" in q.query:
        return urllib.parse.parse_qs(q.query).get("uddg", [href])[0]
    if host.endswith("bing.com") and q.path.startswith("/ck/"):
        u = urllib.parse.parse_qs(q.query).get("u", [""])[0]
        if u.startswith("a1"):
            import base64
            try:
                return base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode("utf-8", "replace")
            except ValueError:
                return href
    return href


def _clean(x: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", x or "")).strip()


def parse_ddg_lite(page: str) -> list[dict]:
    out = []
    links = list(re.finditer(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*class=[\"']result-link[\"'][^>]*>(.*?)</a>", page, re.S))
    links += [m for m in re.finditer(r"<a[^>]+class=[\"']result-link[\"'][^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", page, re.S)]
    links.sort(key=lambda m: m.start())
    for i, m in enumerate(links):
        end = links[i + 1].start() if i + 1 < len(links) else len(page)
        sn = re.search(r"class=[\"']result-snippet[\"'][^>]*>(.*?)</td>", page[m.end():end], re.S)
        href = _unwrap(m.group(1))
        if href.startswith("http"):
            out.append({"title": _clean(m.group(2)), "url": href, "snippet": _clean(sn.group(1)) if sn else ""})
    return out


def _bing(query: str, n: int, timeout: float) -> list[dict]:
    _, _, _, page = fetch("https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "setlang": "en"}), timeout)
    return parse_bing(page)[:n]


def parse_bing(page: str) -> list[dict]:
    out = []
    for blk in re.findall(r'<li class="b_algo"[^>]*>(.*?)</li>', page, re.S):
        a = re.search(r"<h2[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", blk, re.S)
        if not a:
            continue
        sn = re.search(r"<p[^>]*>(.*?)</p>", blk, re.S)
        href = _unwrap(a.group(1))
        if href.startswith("http"):
            out.append({"title": _clean(a.group(2)), "url": href, "snippet": _clean(sn.group(1)) if sn else ""})
    return out


# Set by the app: (query, n) -> list[dict] using Pakman's own Edge window. Search engines often hand scripts a
# "are you a robot" page with no results; a real browser gets the real page.
BROWSER_SEARCH = None
last_search_report: list[str] = []          # which engines were tried and what happened (shown in diagnostics)


def parse_ddg(page: str) -> list[dict]:
    results = []
    pat = re.compile(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)', re.S)
    for m in pat.finditer(page):
        href, title, tail = m.group(1), m.group(2), m.group(3)
        href = html.unescape(href)
        if href.startswith("//"):
            href = "https:" + href
        q = urllib.parse.urlparse(href)
        if "duckduckgo.com" in (q.hostname or "") and "uddg" in q.query:
            href = urllib.parse.parse_qs(q.query).get("uddg", [href])[0]
        if not href.startswith("http"):
            continue
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', tail, re.S)
        results.append({"title": html.unescape(re.sub(r"<[^>]+>", "", title)).strip(), "url": href,
                        "snippet": html.unescape(re.sub(r"<[^>]+>", "", sn.group(1))).strip() if sn else ""})
    return results


def _searxng(query: str, base: str, n: int, timeout: float) -> list[dict]:
    url = base.rstrip("/") + "/search?" + urllib.parse.urlencode({"q": query, "format": "json"})
    _, _, _, body = fetch(url, timeout, allow_private=True)      # a self-hosted instance is usually on localhost
    return [{"title": r.get("title", ""), "url": r["url"], "snippet": r.get("content", "")}
            for r in json.loads(body).get("results", [])[:n] if r.get("url")]


def _brave(query: str, key: str, n: int, timeout: float) -> list[dict]:
    url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": n})
    req = urllib.request.Request(url, headers={"X-Subscription-Token": key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise WebError(f"Brave search failed: {e}") from e
    return [{"title": r.get("title", ""), "url": r["url"], "snippet": r.get("description", "")}
            for r in data.get("web", {}).get("results", [])[:n]]


def search(query: str, cfg, vault=None, n: int = 8) -> list[dict]:
    timeout = float(cfg.get("research.timeout", 15))
    backend = cfg.get("research.search_backend", "ddg")
    if backend == "searxng" and cfg.get("research.searxng_url"):
        return _searxng(query, cfg.get("research.searxng_url"), n, timeout)
    if backend == "brave" and vault is not None and vault.get("brave_api_key"):
        return _brave(query, vault.get("brave_api_key"), n, timeout)
    report = []
    engines = [("duckduckgo", _ddg), ("duckduckgo-lite", _ddg_lite), ("bing", _bing)]
    if BROWSER_SEARCH is not None and cfg.get("research.browser_fallback", True):
        engines.append(("browser", lambda q, k, t: BROWSER_SEARCH(q, k)))
    for name, fn in engines:
        try:
            res = fn(query, n, timeout)
        except Exception as e:  # noqa: BLE001 - try the next engine
            report.append(f"{name}: {type(e).__name__}: {str(e)[:80]}")
            continue
        if res:
            report.append(f"{name}: {len(res)} results")
            last_search_report[:] = report
            return res
        report.append(f"{name}: 0 results (probably a robot check page)")
    last_search_report[:] = report
    return []
