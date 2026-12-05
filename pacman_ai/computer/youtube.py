"""YouTube without extra tools: search YouTube itself, pick a real video, and open exactly that video.

No yt-dlp, no API key. It reads the search page's embedded result data (`ytInitialData`), so it finds the actual videos, their titles and
channels, and can sort by newest ("the latest video from <creator>"). If YouTube changes its page format and nothing can be read, the
caller falls back to opening the normal search results page - it never pretends it played something it didn't.
It only READS public search results and opens a link in your browser; it never signs in or posts anything."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
SORT_NEWEST = "CAI%3D"          # YouTube's "sort by upload date" search filter
SORT_VIEWS = "CAM%3D"
VIDEO_ONLY = "EgIQAQ%253D%253D"  # filter: videos only (no channels/playlists)


def search_url(query: str, newest: bool = False) -> str:
    sp = SORT_NEWEST if newest else VIDEO_ONLY
    return "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query) + "&sp=" + sp


def _walk(o, out: list):
    if isinstance(o, dict):
        if "videoRenderer" in o and isinstance(o["videoRenderer"], dict):
            out.append(o["videoRenderer"])
        for v in o.values():
            _walk(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk(v, out)


def _text(node) -> str:
    if not isinstance(node, dict):
        return ""
    if "simpleText" in node:
        return str(node["simpleText"])
    return "".join(r.get("text", "") for r in node.get("runs", []) if isinstance(r, dict))


def parse_results(html: str, limit: int = 8) -> list[dict]:
    """[{id, title, channel, length, published}] from a YouTube search results page."""
    m = re.search(r"ytInitialData\s*=\s*", html)
    if not m:
        return []
    try:
        data, _ = json.JSONDecoder().raw_decode(html[m.end():])
    except ValueError:
        return []
    renderers: list = []
    _walk(data, renderers)
    out, seen = [], set()
    for r in renderers:
        vid = r.get("videoId", "")
        if not re.fullmatch(r"[\w-]{11}", vid) or vid in seen:
            continue
        seen.add(vid)
        out.append({"id": vid, "title": _text(r.get("title")), "channel": _text(r.get("ownerText") or r.get("longBylineText")),
                    "length": _text(r.get("lengthText")), "published": _text(r.get("publishedTimeText")),
                    "live": any("LIVE" in str(b) for b in r.get("badges", []))})
        if len(out) >= limit:
            break
    return out


def search(query: str, newest: bool = False, urlopen=urllib.request.urlopen, timeout: float = 10) -> list[dict]:
    req = urllib.request.Request(search_url(query, newest), headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Cookie": "CONSENT=YES+1"})
    with urlopen(req, timeout=timeout) as r:
        html = r.read().decode("utf-8", "ignore")
    return parse_results(html)


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}&autoplay=1"
