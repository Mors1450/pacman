"""Make pictures: "generate a picture of a neon tiger in the rain".

Uses Pollinations' free image service (no account, no key). Your prompt is sent to that online service, which is said in
the tool description and in the reply; turn it off with images.enabled = false. Free use is rate-limited (one picture about
every 45 seconds); Pakman waits its turn instead of failing. Pictures are saved in your data folder (images/) and shown in the chat.
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import paths

BASE = "https://image.pollinations.ai/prompt/"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Pakman/4.1"
NAME_RE = re.compile(r"^img-\d{8}-\d{6}-\d{1,9}\.(?:png|jpg)$")


class ImageMaker:
    def __init__(self, cfg, audit, opener=None, sleep=time.sleep):
        self.cfg, self.audit = cfg, audit
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep
        self._last = 0.0

    def folder(self):
        return paths.sub("images")

    def generate(self, prompt: str, size: str = "square", seed: int | None = None) -> str:
        if not self.cfg.get("images.enabled", True):
            return "Making pictures is turned off (Settings: images.enabled)."
        prompt = re.sub(r"\s+", " ", str(prompt or "")).strip()[:400]
        if len(prompt) < 3:
            raise ValueError("describe the picture you want")
        w, h = {"square": (768, 768), "wide": (1024, 576), "tall": (576, 1024)}.get(str(size).lower(), (768, 768))
        seed = int(seed) if str(seed or "").strip().lstrip("-").isdigit() else int(time.time()) % 1_000_000
        url = BASE + urllib.parse.quote(prompt, safe="") + "?" + urllib.parse.urlencode({"width": w, "height": h, "seed": seed, "safe": "true"})
        wait = 46 - (time.time() - self._last)
        if wait > 0:
            self.sleep(wait)                                   # the free service allows one picture about every 45 s
        data, ctype = b"", ""
        for attempt in range(2):
            self._last = time.time()
            try:
                with self.opener(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/*"}), timeout=120) as r:
                    ctype = (r.headers.get("Content-Type") or "").lower()
                    data = r.read(15 * 1024 * 1024)
                break
            except urllib.error.HTTPError as e:
                if e.code in (402, 429) and attempt == 0:
                    ra = e.headers.get("Retry-After") if e.headers else None
                    self.sleep(min(90, float(ra) if ra and str(ra).isdigit() else 46))
                    continue
                raise RuntimeError(f"the picture service said HTTP {e.code}") from None
            except (urllib.error.URLError, OSError) as e:
                raise RuntimeError(f"couldn't reach the picture service ({type(e).__name__}); check the internet connection") from None
        if not data or not (ctype.startswith("image/") or data[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"\xff\xd8\xff\xdb")):
            raise RuntimeError("the picture service didn't send back a picture")
        ext = "png" if data[:4] == b"\x89PNG" else "jpg"
        name = time.strftime("img-%Y%m%d-%H%M%S-") + f"{seed}.{ext}"
        (self.folder() / name).write_bytes(data)
        self.audit.log("image_generated", name=name, prompt=prompt[:200])
        return f"[[image:{name}]]\nHere it is (made by the free Pollinations image service from your description). Saved as {self.folder() / name}"

    # ------------------------------------------------------------------ finding real photos ("pull up a photo of ...")
    @staticmethod
    def parse_bing_images(page: str) -> list[dict]:
        """Bing Images results: each tile carries JSON with the full-size image URL (murl) and the page it's from (purl)."""
        import html as _html
        import json as _json
        out = []
        for m in re.finditer(r'\bm="(\{[^"]+\})"', page):
            try:
                d = _json.loads(_html.unescape(m.group(1)))
            except ValueError:
                continue
            if d.get("murl", "").startswith("http"):
                out.append({"img": d["murl"], "page": d.get("purl", ""), "title": d.get("t", "")})
        return out

    def find_photo(self, query: str, fetch=None, opener=None, browser_html=None) -> str:
        """Find a real photo on the web, save it, and show it. Nothing is generated."""
        from ..computer import web
        query = re.sub(r"\s+", " ", str(query or "")).strip(" .?!")[:200]
        if len(query) < 2:
            raise ValueError("say what you want a photo of")
        fetch = fetch or web.fetch
        url = "https://www.bing.com/images/search?" + urllib.parse.urlencode({"q": query, "form": "HDRSC2", "first": "1"})
        hits = []
        try:
            hits = self.parse_bing_images(fetch(url, timeout=12)[3])
        except Exception:  # noqa: BLE001
            hits = []
        if not hits and browser_html is not None:             # the script got a robot page: ask the hidden Edge window
            try:
                hits = self.parse_bing_images(browser_html(url) or "")
            except Exception:  # noqa: BLE001
                hits = []
        opener = opener or urllib.request.urlopen
        for h in hits[:8]:
            try:
                web.check_url(h["img"])
                with opener(urllib.request.Request(h["img"], headers={"User-Agent": UA, "Accept": "image/*"}), timeout=15) as r:
                    data = r.read(8 * 1024 * 1024 + 1)
            except Exception:  # noqa: BLE001 - dead links are common; try the next one
                continue
            if len(data) > 8 * 1024 * 1024 or len(data) < 2000:
                continue
            if data[:4] == b"\x89PNG":
                ext = "png"
            elif data[:3] == b"\xff\xd8\xff":
                ext = "jpg"
            else:
                continue                                       # webp/gif/svg/html: skip rather than show something broken
            name = time.strftime("img-%Y%m%d-%H%M%S-") + f"{int(time.time() * 1000) % 1_000_000_000}.{ext}"
            (self.folder() / name).write_bytes(data)
            src = urllib.parse.urlparse(h["page"] or h["img"]).hostname or "the web"
            self.audit.log("photo_found", name=name, query=query[:120], source=src)
            return f"[[image:{name}]]\n{query[:1].upper() + query[1:]} (photo from {src})."
        import webbrowser
        webbrowser.open("https://www.bing.com/images/search?" + urllib.parse.urlencode({"q": query}))
        return f"I couldn't load a photo here, so I opened image results for \"{query}\" in your browser."

    def read(self, name: str) -> tuple[bytes, str]:
        if not NAME_RE.match(str(name or "")):
            raise ValueError("bad picture name")
        p = self.folder() / name
        return p.read_bytes(), ("image/png" if name.endswith(".png") else "image/jpeg")
