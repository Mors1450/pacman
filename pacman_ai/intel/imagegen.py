"""Make pictures: "generate a picture of a neon tiger in the rain".

Uses Pollinations' free image service (no account, no key). Your prompt is sent to that online service, which is said in
the tool description and in the reply; turn it off with images.enabled = false. Free use is rate-limited (one picture about
every 45 seconds); Pakman waits its turn instead of failing. Pictures are saved in your data folder (images/) and shown in the chat.
"""
from __future__ import annotations

import os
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

    def find_photo(self, query: str, fetch=None, opener=None, browser_html=None, desktop: bool | None = None, show=None) -> str:
        """Find real photos on the web, COMPARE several, keep the best one, save it, show it in the chat and (on Windows) open
        it on the screen. Nothing is generated. 'Best' = it loads as a real JPEG/PNG, is not a watermarked stock-photo site,
        is large (up to 1920x1080 counts), landscape-friendly, and its title matches the request."""
        from concurrent.futures import ThreadPoolExecutor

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
        hits = [h for h in hits if not stock_site(h["img"]) and not stock_site(h.get("page", ""))][:8]

        def load(h):
            try:
                web.check_url(h["img"])
                with opener(urllib.request.Request(h["img"], headers={"User-Agent": UA, "Accept": "image/*"}), timeout=15) as r:
                    data = r.read(8 * 1024 * 1024 + 1)
            except Exception:  # noqa: BLE001 - dead links are common; try the next one
                return None
            if len(data) > 8 * 1024 * 1024 or len(data) < 2000:
                return None
            ext = "png" if data[:4] == b"\x89PNG" else "jpg" if data[:3] == b"\xff\xd8\xff" else ""
            if not ext:
                return None                                    # webp/gif/svg/html: skip rather than show something broken
            w, hgt = image_size(data)
            return {**h, "data": data, "ext": ext, "w": w, "h": hgt, "score": photo_score(w, hgt, h.get("title", ""), query)}
        with ThreadPoolExecutor(max_workers=6) as pool:
            loaded = [x for x in pool.map(load, hits[:6]) if x]
        if not loaded:
            loaded = [x for x in (load(h) for h in hits[6:8]) if x]
        if loaded:
            best = max(loaded, key=lambda x: x["score"])
            name = time.strftime("img-%Y%m%d-%H%M%S-") + f"{int(time.time() * 1000) % 1_000_000_000}.{best['ext']}"
            (self.folder() / name).write_bytes(best["data"])
            page = best.get("page") or best["img"]
            src = urllib.parse.urlparse(page).hostname or "the web"
            self.audit.log("photo_found", name=name, query=query[:120], source=src, compared=len(loaded))
            size = f"{best['w']}x{best['h']} " if best["w"] else ""
            out = [f"[[image:{name}]]", f"{query[:1].upper() + query[1:]} - {size}photo from {src} ({page})."]
            if len(loaded) > 1:
                out.append(f"I compared {len(loaded)} photos and picked the biggest, best-matching one that isn't a watermarked stock image.")
            if desktop is None:
                desktop = bool(self.cfg.get("images.open_on_desktop", True)) and os.name == "nt"
            if desktop:
                out.append((show or show_on_desktop)(self.folder() / name))
            return "\n".join(out)
        import webbrowser
        webbrowser.open("https://www.bing.com/images/search?" + urllib.parse.urlencode({"q": query}))
        return f"I couldn't load a photo here, so I opened image results for \"{query}\" in your browser."

    def read(self, name: str) -> tuple[bytes, str]:
        if not NAME_RE.match(str(name or "")):
            raise ValueError("bad picture name")
        p = self.folder() / name
        return p.read_bytes(), ("image/png" if name.endswith(".png") else "image/jpeg")


# ------------------------------------------------------------------------------------------------ choosing and showing a photo
STOCK = ("shutterstock.", "alamy.", "gettyimages.", "istockphoto.", "dreamstime.", "123rf.", "depositphotos.", "stock.adobe.",
         "bigstockphoto.", "pond5.", "vectorstock.", "canstockphoto.")


def stock_site(url: str) -> bool:
    """Stock-photo libraries watermark their previews - never the photo Pakman puts on your screen."""
    host = (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
    return any(s in host for s in STOCK)


def image_size(data: bytes) -> tuple[int, int]:
    """Width/height from a PNG header or a JPEG start-of-frame marker; (0, 0) when it can't be read."""
    import struct
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            i += 2 + seg
    return 0, 0


def photo_score(w: int, h: int, title: str, query: str) -> float:
    """Bigger is better up to full-HD, very small or very thin images lose, landscape gets a little bonus, and a title that
    mentions what was asked for wins ties."""
    if not w or not h:
        area = 0.15                                           # unreadable size: allowed, but any measured good photo beats it
    else:
        area = min(w, 1920) * min(h, 1080) / (1920 * 1080)
        if w < 500 or h < 350:
            area *= 0.3
        ratio = w / h
        if ratio < 0.5 or ratio > 3.0:
            area *= 0.5
        elif ratio >= 1.2:
            area *= 1.1
    words = [x for x in re.findall(r"[a-z0-9]+", query.lower()) if len(x) > 2]
    hit = sum(1 for x in words if x in str(title or "").lower()) / max(1, len(words))
    return area + 0.25 * hit


def show_on_desktop(path, startfile=None, find=None, launch_edge=None, maximize=None, wait: float = 8.0) -> str:
    """Open the saved photo in its own window on the screen, bring it to the front, and CHECK a window showing it appeared.
    Windows' default photo app first; if none opens one, Microsoft Edge (always on Windows 10/11)."""
    from pathlib import Path as _P
    path = _P(path)
    name = path.name
    if find is None:
        def find():
            from ..winapp import desktop_win
            return [(h, t) for h, t in desktop_win._windows() if name.lower() in t.lower() or path.stem.lower() in t.lower()]

    def await_window(seconds):
        end = time.monotonic() + seconds
        while True:
            hits = find()
            if hits:
                return hits[0]
            if time.monotonic() >= end:
                return None
            time.sleep(0.25)
    opened_by = "your photo app"
    try:
        (startfile or os.startfile)(str(path))               # noqa: S606 - a file Pakman just saved in its own images folder
        got = await_window(wait)
    except OSError:
        got = None
    if not got:
        opened_by = "Microsoft Edge"
        try:
            (launch_edge or _edge)(path)
            got = await_window(wait)
        except OSError:
            got = None
    if not got:
        return f"I saved it to {path}, but couldn't confirm a window showing it opened - it's in the chat above."
    hwnd, title = got
    try:
        (maximize or _maximize)(hwnd)
    except Exception:  # noqa: BLE001 - shown is what matters; big is a bonus
        pass
    return f"It's on your screen now in {opened_by} (window '{title}')."


def _edge(path) -> None:
    import subprocess
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        exe = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
        if base and os.path.exists(exe):
            subprocess.Popen([exe, "--new-window", path.as_uri()])  # noqa: S603 - fixed exe, a file:// URI of Pakman's own file
            return
    raise OSError("Microsoft Edge not found")


def _maximize(hwnd: int) -> None:
    import ctypes
    u = ctypes.WinDLL("user32")
    u.ShowWindow(hwnd, 3)                                   # SW_MAXIMIZE
    from ..winapp import desktop_win
    desktop_win.focus_hwnd(hwnd)

