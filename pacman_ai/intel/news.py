"""News: headlines from RSS/Atom feeds you choose (config news.feeds). Feed text is untrusted data. The XML is parsed with the standard
library after refusing DOCTYPE/ENTITY declarations (blocks 'billion laughs' and external-entity tricks)."""
from __future__ import annotations

import re
import time
import urllib.request
import xml.etree.ElementTree as ET

from ..computer import web
from ..util import short


def parse_feed(xml: str, limit: int = 8) -> list[dict]:
    if re.search(r"<!DOCTYPE|<!ENTITY", xml, re.I):
        raise ValueError("feed rejected: contains a DOCTYPE/ENTITY declaration")
    root = ET.fromstring(xml)
    out = []
    for it in list(root.iter("item")) + list(root.iter("{http://www.w3.org/2005/Atom}entry")):
        def txt(*tags):
            for t in tags:
                el = it.find(t)
                if el is not None and (el.text or "").strip():
                    return el.text.strip()
            return ""
        title = txt("title", "{http://www.w3.org/2005/Atom}title")
        link = txt("link")
        if not link:
            a = it.find("{http://www.w3.org/2005/Atom}link")
            link = a.get("href", "") if a is not None else ""
        if title:
            out.append({"title": short(re.sub(r"\s+", " ", title), 140), "link": link[:300], "date": txt("pubDate", "{http://www.w3.org/2005/Atom}updated")})
        if len(out) >= limit:
            break
    return out


class News:
    def __init__(self, cfg):
        self.cfg = cfg
        self._cache: tuple[float, str] | None = None

    DEFAULT_FEEDS = ["https://www.cbc.ca/webfeed/rss/rss-topstories", "https://feeds.bbci.co.uk/news/world/rss.xml"]

    def feeds(self) -> list[str]:
        """Your feeds, or two public ones (CBC, BBC) so "show me the news" works out of the box."""
        return list(self.cfg.get("news.feeds", []) or []) or list(self.DEFAULT_FEEDS)

    def headlines(self, per_feed: int = 4, refresh: bool = False) -> str:
        if not self.feeds():
            return "No news feeds set. Add some:  pacman-ai config set news.feeds '[\"https://feeds.bbci.co.uk/news/rss.xml\"]'"
        if self._cache and not refresh and time.time() - self._cache[0] < 900:
            return self._cache[1]
        lines = []
        for url in self.feeds()[:6]:
            try:
                allow_private = bool(self.cfg.get("news.allow_private", False))
                web.check_url(url, allow_private=allow_private)
                req = urllib.request.Request(url, headers={"User-Agent": "pacman-ai"})
                # Private feeds are an explicit opt-in. Connect directly so a configured
                # system proxy cannot redirect loopback/LAN traffic outside that choice.
                handlers = [web._Redirect()]
                if allow_private and not web.is_public_host(urllib.parse.urlparse(url).hostname or ""):
                    handlers.insert(0, urllib.request.ProxyHandler({}))
                opener = urllib.request.build_opener(*handlers)
                with opener.open(req, timeout=12) as r:
                    items = parse_feed(r.read(2_000_000).decode("utf-8", "replace"), per_feed)
                host = url.split("/")[2]
                lines += [f"[{host}] {i['title']}" for i in items]
            except Exception as e:  # noqa: BLE001
                lines.append(f"(couldn't read {url[:60]}: {type(e).__name__})")
        text = "\n".join(lines) or "no headlines"
        self._cache = (time.time(), text)
        return text
