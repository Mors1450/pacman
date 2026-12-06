"""Do it on anything: "play Blinding Lights on Spotify", "watch lo-fi on YouTube", "search headphones on Amazon", "open Discord".

One command that knows how to reach lots of apps and sites, and falls back sensibly for ones it doesn't know:
  1. a streaming/search service in the catalog  -> its own search or watch page (YouTube/Spotify go further, see below)
  2. an app installed on this PC                -> launched
  3. anything else                              -> a "feeling lucky" web search for "<service> <thing>"
HONEST LIMITS: this opens the right place with your search already typed in. It only STARTS PLAYING by itself where there is a real
way to: Spotify (needs a free Spotify developer client id/secret in the vault: `vault set spotify_client_id` / `spotify_client_secret`;
the Spotify desktop app must be installed), YouTube (needs yt-dlp), and local files/other searches through mpv + yt-dlp. Logging in to
your accounts is always your job - PacMan never types passwords."""
from __future__ import annotations

import base64
import os
import json
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

q = urllib.parse.quote_plus


@dataclass
class Service:
    name: str
    aliases: tuple
    home: str
    search: str = ""           # URL with {q}
    kind: str = "web"          # music | video | web | chat | shop | map
    app: str = ""              # desktop app command, if there is one


CATALOG: list[Service] = [
    Service("spotify", ("spotify",), "https://open.spotify.com", "https://open.spotify.com/search/{q}", "music", "spotify"),
    Service("youtube", ("youtube", "yt", "you tube"), "https://www.youtube.com", "https://www.youtube.com/results?search_query={q}", "video"),
    Service("youtube music", ("youtube music", "yt music"), "https://music.youtube.com", "https://music.youtube.com/search?q={q}", "music"),
    Service("apple music", ("apple music",), "https://music.apple.com", "https://music.apple.com/search?term={q}", "music"),
    Service("soundcloud", ("soundcloud",), "https://soundcloud.com", "https://soundcloud.com/search?q={q}", "music"),
    Service("pandora", ("pandora",), "https://www.pandora.com", "https://www.pandora.com/search/{q}", "music"),
    Service("tidal", ("tidal",), "https://listen.tidal.com", "https://listen.tidal.com/search?q={q}", "music"),
    Service("netflix", ("netflix",), "https://www.netflix.com", "https://www.netflix.com/search?q={q}", "video"),
    Service("hulu", ("hulu",), "https://www.hulu.com", "https://www.hulu.com/search?q={q}", "video"),
    Service("disney plus", ("disney plus", "disney+", "disney"), "https://www.disneyplus.com", "https://www.disneyplus.com/search/{q}", "video"),
    Service("prime video", ("prime video", "amazon prime", "prime"), "https://www.primevideo.com", "https://www.primevideo.com/search/?phrase={q}", "video"),
    Service("max", ("hbo max", "hbo", "max"), "https://www.max.com", "https://www.max.com/search?q={q}", "video"),
    Service("twitch", ("twitch",), "https://www.twitch.tv", "https://www.twitch.tv/search?term={q}", "video"),
    Service("vimeo", ("vimeo",), "https://vimeo.com", "https://vimeo.com/search?q={q}", "video"),
    Service("tiktok", ("tiktok", "tik tok"), "https://www.tiktok.com", "https://www.tiktok.com/search?q={q}", "video"),
    Service("google", ("google", "the web", "the internet"), "https://www.google.com", "https://www.google.com/search?q={q}", "web"),
    Service("duckduckgo", ("duckduckgo", "duck duck go", "ddg"), "https://duckduckgo.com", "https://duckduckgo.com/?q={q}", "web"),
    Service("bing", ("bing",), "https://www.bing.com", "https://www.bing.com/search?q={q}", "web"),
    Service("wikipedia", ("wikipedia", "wiki"), "https://en.wikipedia.org", "https://en.wikipedia.org/w/index.php?search={q}", "web"),
    Service("reddit", ("reddit",), "https://www.reddit.com", "https://www.reddit.com/search/?q={q}", "web"),
    Service("github", ("github",), "https://github.com", "https://github.com/search?q={q}", "web"),
    Service("stack overflow", ("stack overflow", "stackoverflow"), "https://stackoverflow.com", "https://stackoverflow.com/search?q={q}", "web"),
    Service("x", ("twitter", "x.com"), "https://x.com", "https://x.com/search?q={q}", "web"),
    Service("linkedin", ("linkedin",), "https://www.linkedin.com", "https://www.linkedin.com/search/results/all/?keywords={q}", "web"),
    Service("amazon", ("amazon",), "https://www.amazon.com", "https://www.amazon.com/s?k={q}", "shop"),
    Service("ebay", ("ebay",), "https://www.ebay.com", "https://www.ebay.com/sch/i.html?_nkw={q}", "shop"),
    Service("etsy", ("etsy",), "https://www.etsy.com", "https://www.etsy.com/search?q={q}", "shop"),
    Service("walmart", ("walmart",), "https://www.walmart.com", "https://www.walmart.com/search?q={q}", "shop"),
    Service("target", ("target",), "https://www.target.com", "https://www.target.com/s?searchTerm={q}", "shop"),
    Service("maps", ("google maps", "maps", "directions"), "https://www.google.com/maps", "https://www.google.com/maps/search/{q}", "map"),
    Service("gmail", ("gmail", "google mail"), "https://mail.google.com", "https://mail.google.com/mail/u/0/#search/{q}", "web"),
    Service("google calendar", ("google calendar", "my calendar"), "https://calendar.google.com", "", "web"),
    Service("google drive", ("google drive", "drive"), "https://drive.google.com", "https://drive.google.com/drive/search?q={q}", "web"),
    Service("google docs", ("google docs", "docs"), "https://docs.google.com", "", "web"),
    Service("chatgpt", ("chatgpt",), "https://chatgpt.com", "", "web"),
    Service("discord", ("discord",), "https://discord.com/app", "", "chat", "discord"),
    Service("whatsapp", ("whatsapp", "whats app"), "https://web.whatsapp.com", "", "chat", "whatsapp-desktop"),
    Service("telegram", ("telegram",), "https://web.telegram.org", "", "chat", "telegram-desktop"),
    Service("messenger", ("messenger", "facebook messenger"), "https://www.messenger.com", "", "chat"),
    Service("facebook", ("facebook",), "https://www.facebook.com", "https://www.facebook.com/search/top?q={q}", "web"),
    Service("instagram", ("instagram", "insta"), "https://www.instagram.com", "https://www.instagram.com/explore/search/keyword/?q={q}", "web"),
    Service("slack", ("slack",), "https://app.slack.com", "", "chat", "slack"),
    Service("zoom", ("zoom",), "https://zoom.us", "", "chat", "zoom"),
    Service("outlook", ("outlook",), "https://outlook.live.com", "", "web"),
    Service("notion", ("notion",), "https://www.notion.so", "", "web"),
    Service("canvas", ("canvas",), "https://canvas.instructure.com", "", "web"),
    Service("shopify", ("shopify",), "https://admin.shopify.com", "", "web"),
    Service("stripe", ("stripe",), "https://dashboard.stripe.com", "", "web"),
    Service("paypal", ("paypal",), "https://www.paypal.com", "", "web"),
    Service("kali tools", ("kali tools", "kali"), "https://www.kali.org/tools/", "https://www.kali.org/tools/", "web"),
]

_BY_ALIAS: dict[str, Service] = {}
for _s in CATALOG:
    for _a in _s.aliases + (_s.name,):
        _BY_ALIAS[_a] = _s
# longest names first, so "youtube music" wins over "youtube" and "google calendar" over "google"
ALIAS_PATTERN = "|".join(re.escape(a) for a in sorted(_BY_ALIAS, key=len, reverse=True))

PLAY = {"play", "put on", "listen to", "listen", "stream", "queue", "shuffle"}
WATCH = {"watch", "stream"}
OPEN = {"open", "go to", "launch", "start", "show", "pull up", "visit", "load"}
SEARCH = {"search", "search for", "find", "look up", "look for", "lookup", "browse", "shop for", "buy"}


def resolve(name: str) -> Service | None:
    raw = (name or "").strip().lower().rstrip(".!?")
    if raw in _BY_ALIAS:
        return _BY_ALIAS[raw]
    n = re.sub(r"^(?:my|the)\s+", "", raw)
    n = re.sub(r"\s+(?:app|website|site|please)$", "", n).strip()
    return _BY_ALIAS.get(n)


def search_url(svc: Service, query: str) -> str:
    return svc.search.format(q=q(query)) if svc.search else svc.home


class Services:
    """`opener(url)` opens a web page, `launcher(app)` starts a desktop app: both are the app's own safe, audited functions."""

    def __init__(self, cfg, vault, opener, launcher, run=subprocess.run, urlopen=urllib.request.urlopen, which=shutil.which, sleep=time.sleep):
        self.cfg, self.vault, self.opener, self.launcher = cfg, vault, opener, launcher
        self.run, self.urlopen, self.which, self.sleep = run, urlopen, which, sleep
        self._tok: tuple[float, str] | None = None
        self.win = None                     # tests swap in a fake Windows layer (Spotify window title, media keys)
        self.startfile = None
        self.force_windows = False

    # ------------------------------------------------------------------ public
    # state for follow-ups ("another one", "the latest from this creator", "play it")
    last_video: dict | None = None
    _results: list = []
    _idx = 0
    awaiting: tuple[str, float] | None = None          # (service, when) after "what would you like to watch?"

    def go(self, action: str, query: str = "", service: str = "", creator: str = "", newest=False) -> str:
        action = (action or "open").lower().strip()
        query = (query or "").strip()
        newest = str(newest).lower() in ("1", "true", "yes")
        if action == "next":
            return self._next_video()
        if (service or "").lower().strip().replace("you tube", "youtube") == "youtube" and (query or creator or newest) and action in PLAY | WATCH | {"search", "find"}:
            return self._youtube_request(action, query, creator, newest)
        if (service or "").lower().strip() == "youtube" and action in PLAY | WATCH | {"search", "find"} and not query:
            self.awaiting = ("youtube", time.time())
            return f"{self.opener(resolve('youtube').home)} (opened YouTube - what would you like to watch? Say e.g. 'find a video about Linux')"
        svc = resolve(service) if service else None
        if service and svc is None:
            return self._unknown(action, query, service)
        if svc is None:                                   # "play <thing>" with no service: whatever is already playing music, else mpv
            return self._play_anywhere(query) if (action in PLAY and query) else (self.opener(search_url(resolve("google"), query)) if query else "Tell me what to do and where, e.g. 'play jazz on Spotify'.")
        if svc.name == "spotify" and query and action not in OPEN:
            return self._spotify(query, action)
        if svc.name == "youtube" and query and action in PLAY | WATCH:
            return self._youtube(query)
        if not query or (action in OPEN and not query):
            return self._open_service(svc)
        return f"{self.opener(search_url(svc, query))} (searching {svc.name} for \"{query}\")"

    # ------------------------------------------------------------------ pieces
    def _open_service(self, svc: Service) -> str:
        if svc.app and self.which(svc.app):
            try:
                return self.launcher(svc.app)
            except Exception:  # noqa: BLE001 - fall back to the website
                pass
        return f"{self.opener(svc.home)} ({svc.name})"

    def _unknown(self, action: str, query: str, service: str) -> str:
        name = re.sub(r"^(?:my|the)\s+", "", service.strip().lower())
        slug = name.replace(" ", "-")
        for cand in (slug, name.replace(" ", "")):
            if self.which(cand):
                try:
                    return self.launcher(cand)
                except Exception:  # noqa: BLE001
                    pass
        text = f"{name} {query}".strip()
        return f"{self.opener('https://duckduckgo.com/?q=' + q('!ducky ' + text))} (I don't know \"{name}\" by name, so I searched the web for it)"

    def _spotify_installed_win(self) -> bool:
        win = self.win
        if win is None:
            from ..winapp import desktop_win as win
        try:
            if win.spotify_title() is not None:
                return True
        except Exception:  # noqa: BLE001
            pass
        return any(os.path.isfile(os.path.join(os.environ.get(v, ""), *rel)) for v, rel in
                   (("APPDATA", ("Spotify", "Spotify.exe")), ("LOCALAPPDATA", ("Microsoft", "WindowsApps", "Spotify.exe"))) if os.environ.get(v))

    def _play_anywhere(self, query: str) -> str:
        query = re.sub(r"^(?:some|a few|a bit of)\s+", "", query.strip(), flags=re.I) or query
        if (os.name == "nt" or self.force_windows) and self._spotify_installed_win():
            return self._spotify_win(query)                  # "play drake": Spotify if you have it
        if self.which("playerctl"):
            r = self.run(["playerctl", "-l"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and "spotify" in r.stdout.lower():
                return self._spotify(query, "play")
        if self.which("mpv") and self.which("yt-dlp"):
            subprocess.Popen(["mpv", "--no-video", "--really-quiet", f"ytdl://ytsearch1:{query}"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return f"playing \"{query}\" (say 'stop music' to end it)"
        return self.opener(search_url(resolve("youtube"), query)) + f" (searching YouTube for \"{query}\"; install mpv + yt-dlp and I can play it directly)"

    # ---- YouTube: real search, a real video, and the follow-ups that depend on it
    def _yt_search(self, query: str, newest: bool) -> list:
        from . import youtube
        try:
            return youtube.search(query, newest, urlopen=self.urlopen)
        except Exception:  # noqa: BLE001 - offline / page changed: caller falls back to the results page
            return []

    def _youtube_request(self, action: str, query: str, creator: str, newest: bool) -> str:
        from . import youtube
        self.awaiting = None
        if creator == "this" or (creator and creator.lower() in ("him", "her", "them")):
            if not self.last_video:
                return "Which creator? I don't have a recent video to go by - say the channel's name."
            creator = self.last_video.get("channel", "")
        q = " ".join(x for x in (creator, query) if x).strip()
        if not q:
            self.awaiting = ("youtube", time.time())
            return f"{self.opener(resolve('youtube').home)} (opened YouTube - what would you like to watch?)"
        if action in ("search", "find") and False:
            pass
        results = self._yt_search(q, newest)
        if action == "search" and not self._wants_play():
            self._results, self._idx = results, 0
            return f"{self.opener(youtube.search_url(q, newest))} (YouTube results for \"{q}\"{' - newest first' if newest else ''})"
        if not results and not newest and self.which("yt-dlp"):
            return self._youtube(q)                           # direct search failed: yt-dlp can still pick the top result
        if not results:
            return f"{self.opener(youtube.search_url(q, newest))} (couldn't pick a video automatically, so here are YouTube's results for \"{q}\")"
        self._results, self._idx = results, 0
        return self._play_result(0, q, newest)

    @staticmethod
    def _wants_play() -> bool:
        return False

    def _play_result(self, i: int, q: str, newest: bool = False) -> str:
        from . import youtube
        v = self._results[i]
        self.last_video = v
        self._idx = i
        opened = self.opener(youtube.watch_url(v["id"]))
        by = f" by {v['channel']}" if v.get("channel") else ""
        return f"{opened} (playing \"{v['title']}\"{by}{' - the newest' if newest and i == 0 else ''}. Say 'another one' for the next result.)"

    def _next_video(self) -> str:
        if not self._results or self._idx + 1 >= len(self._results):
            return "I don't have another result queued - tell me what to look for."
        return self._play_result(self._idx + 1, "")

    def _youtube(self, query: str) -> str:
        if self.which("yt-dlp"):
            r = self.run(["yt-dlp", "--get-id", "--no-warnings", f"ytsearch1:{query}"], capture_output=True, text=True, timeout=25)
            vid = (r.stdout or "").strip().splitlines()[0] if r.returncode == 0 and (r.stdout or "").strip() else ""
            if re.fullmatch(r"[\w-]{11}", vid):
                return f"{self.opener('https://www.youtube.com/watch?v=' + vid)} (top YouTube result for \"{query}\")"
        return f"{self.opener(search_url(resolve('youtube'), query))} (YouTube results for \"{query}\")"

    # ---- Spotify
    def _token(self) -> str | None:
        try:
            cid = self.vault.get("spotify_client_id") if self.vault else None
            sec = self.vault.get("spotify_client_secret") if self.vault else None
        except Exception:  # noqa: BLE001 - a locked vault just means no hands-free Spotify
            return None
        if not (cid and sec):
            return None
        if self._tok and self._tok[0] > time.time() + 30:
            return self._tok[1]
        req = urllib.request.Request("https://accounts.spotify.com/api/token", data=b"grant_type=client_credentials", method="POST",
                                     headers={"Authorization": "Basic " + base64.b64encode(f"{cid}:{sec}".encode()).decode(),
                                              "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with self.urlopen(req, timeout=10) as r:
                d = json.loads(r.read().decode())
            self._tok = (time.time() + int(d.get("expires_in", 3000)), d["access_token"])
            return self._tok[1]
        except Exception:  # noqa: BLE001 - bad keys / offline: fall back to opening the search
            return None

    def spotify_find(self, query: str, kind: str = "track") -> tuple[str, str] | None:
        tok = self._token()
        if not tok:
            return None
        url = f"https://api.spotify.com/v1/search?type={kind}&limit=1&q={q(query)}"
        try:
            with self.urlopen(urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"}), timeout=10) as r:
                items = json.loads(r.read().decode()).get(kind + "s", {}).get("items", [])
        except Exception:  # noqa: BLE001
            return None
        if not items:
            return None
        it = items[0]
        who = ", ".join(a["name"] for a in it.get("artists", [])[:2]) if it.get("artists") else ""
        return it["uri"], (f"{it['name']} - {who}" if who else it["name"])

    TOP_HITS = ("spotify:playlist:37i9dQZF1DXcBWIGoYBM5M", "Today's Top Hits")

    def _spotify_uri_from_web(self, query: str) -> tuple[str, str] | None:
        """No Spotify API keys: find the song's open.spotify.com page with a normal web search and turn it into an app link."""
        from . import web
        try:
            hits = web.search(f"{query} site:open.spotify.com", self.cfg, self.vault, 6)
        except Exception:  # noqa: BLE001
            return None
        for h in hits:
            m = re.search(r"open\.spotify\.com/(?:intl-[a-z]+/)?(track|playlist|album|artist)/([A-Za-z0-9]{10,})", h.get("url", ""))
            if m:
                label = re.split(r"\s+[|\-]\s+(?:song|Spotify|playlist|album)", h.get("title", ""), maxsplit=1)[0].strip() or query
                return f"spotify:{m.group(1)}:{m.group(2)}", label
        return None

    def _spotify_win(self, query: str) -> str:
        """Windows: open the song/playlist in the Spotify app and make sure it really plays (checked from Spotify's window title)."""
        win = self.win
        if win is None:
            from ..winapp import desktop_win as win
        startfile = self.startfile or os.startfile
        uri = label = None
        if re.fullmatch(r"(?i)\s*today'?s top hits\s*", query):
            uri, label = self.TOP_HITS
        key = re.sub(r"\s+", " ", query.lower()).strip()
        cache = dict(self.cfg.get("spotify.uri_cache", {}) or {})
        if not uri and isinstance(cache.get(key), list) and len(cache[key]) == 2:
            uri, label = cache[key]                          # asked for before: no search at all (instant)
        if not uri:
            hit = self.spotify_find(re.sub(r"\b(?:the\s+)?playlist\b", "", query, flags=re.I).strip() or query,
                                    "playlist" if re.search(r"\bplaylist\b", query, re.I) else "track")
            uri, label = hit if hit else (None, None)
        if not uri:
            hit = self._spotify_uri_from_web(query)
            uri, label = hit if hit else (None, None)
        if not uri:
            startfile("spotify:search:" + urllib.parse.quote(query))
            return f"Opened Spotify's search for \"{query}\" - press play on the top result."
        if key and cache.get(key) != [uri, label]:
            cache[key] = [uri, label]
            if len(cache) > 60:
                cache = dict(list(cache.items())[-60:])
            try:
                self.cfg.set("spotify.uri_cache", cache)
            except Exception:  # noqa: BLE001 - a cache, never a reason to fail
                pass
        before = win.spotify_title()
        startfile(uri)
        words = {w for w in re.findall(r"[a-z0-9]{3,}", (label or "").lower())}
        ours = lambda t: (":playlist:" in uri or ":album:" in uri or ":artist:" in uri   # noqa: E731
                          or bool(words & set(re.findall(r"[a-z0-9]{3,}", (t or "").lower()))))
        title, pressed = None, False
        for i in range(24):                                  # check 4x a second for up to 6 s
            self.sleep(0.25)
            title = win.spotify_title()
            if title and win.spotify_state(title) == "playing" and title != before and (not pressed or ours(title)):
                return f"Playing {title} on Spotify."
            if i == 7 and win.spotify_state(title) != "playing":   # 2 s in and still paused: press play now, don't wait
                win.media_smart("play")
                pressed = True
        if pressed and win.spotify_state(title) == "playing":
            if ours(title):
                return f"Playing {title} on Spotify."
            win.media_smart("pause")                         # it resumed the OLD song instead: don't pretend
        elif not pressed and win.spotify_state(title) != "playing":
            win.media_smart("play")
            self.sleep(1.5)
            title = win.spotify_title()
            if win.spotify_state(title) == "playing" and title != before:
                return f"Playing {title} on Spotify."
        return f"Opened {label} in Spotify, but it didn't start by itself - press play on it."

    def _spotify(self, query: str, action: str) -> str:
        if os.name == "nt" or self.force_windows:
            return self._spotify_win(query)
        spotify_running = False
        if self.which("playerctl"):
            r = self.run(["playerctl", "-l"], capture_output=True, text=True, timeout=5)
            spotify_running = r.returncode == 0 and "spotify" in r.stdout.lower()
        kind = "playlist" if re.search(r"\bplaylist\b", query, re.I) else "artist" if re.search(r"^(?:some\s+)?(?:music\s+)?by\s", query, re.I) else "track"
        clean = re.sub(r"\b(?:the\s+)?playlist\b", "", query, flags=re.I).strip() or query
        hit = self.spotify_find(clean, kind)
        if hit and self.which("playerctl"):
            uri, label = hit
            if not spotify_running and self.which("spotify"):
                self.launcher("spotify")
                for _ in range(20):                        # wait up to ~10 s for the app to register with the system
                    self.sleep(0.5)
                    r = self.run(["playerctl", "-l"], capture_output=True, text=True, timeout=5)
                    if r.returncode == 0 and "spotify" in r.stdout.lower():
                        spotify_running = True
                        break
            if spotify_running:
                r = self.run(["playerctl", "-p", "spotify", "open", uri], capture_output=True, text=True, timeout=10)
                if r.returncode == 0:
                    return f"playing {label} on Spotify"
        if self.which("spotify"):                           # no API keys / no playerctl: open the search inside the app
            self.run(["xdg-open", "spotify:search:" + urllib.parse.quote(query)], capture_output=True, timeout=10)
            return f"opened Spotify's search for \"{query}\" - press play on the top result (for hands-free play: pacman-ai vault set spotify_client_id / spotify_client_secret)"
        return f"{self.opener(search_url(resolve('spotify'), query))} (Spotify web search for \"{query}\"; install the Spotify app + add the free API keys for hands-free play)"
