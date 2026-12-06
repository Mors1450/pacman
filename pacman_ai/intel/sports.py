"""Scores without an account: "did the Leafs win last night", "who won the game" (your team), "is the Raptors game on".

Uses ESPN's public scoreboards (no key) for the NHL, NBA, NFL, MLB, MLS, Premier League, WNBA and college football, looking
from three days back to two days ahead. Only the league scoreboards are requested; nothing about you is sent."""
from __future__ import annotations

import json
import re
import threading
import urllib.request
from datetime import datetime, timedelta

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Pakman/4.2"
BASE = "https://site.api.espn.com/apis/site/v2/sports/{}/scoreboard?dates={}&limit=300"
LEAGUES = ["hockey/nhl", "basketball/nba", "football/nfl", "baseball/mlb", "soccer/usa.1", "soccer/eng.1", "basketball/wnba",
           "football/college-football"]
STOP = {"the", "a", "game", "match", "team", "did", "win", "lose", "won", "lost", "last", "night", "tonight", "today", "yesterday", "score",
        "of", "what", "was", "is", "how", "do", "does", "my", "fc"}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP}


def _team_names(t: dict) -> str:
    return " ".join(str(t.get(k, "")) for k in ("displayName", "shortDisplayName", "name", "location", "abbreviation", "nickname"))


class Scores:
    def __init__(self, cfg, opener=urllib.request.urlopen, now=None):
        self.cfg, self.opener = cfg, opener
        self.now = now or datetime.now

    def _board(self, league: str, dates: str) -> list[dict]:
        try:
            req = urllib.request.Request(BASE.format(league, dates), headers={"User-Agent": UA, "Accept": "application/json"})
            with self.opener(req, timeout=10) as r:
                return json.loads(r.read(3_000_000).decode("utf-8", "replace")).get("events", []) or []
        except Exception:  # noqa: BLE001 - one league not answering must not hide the others
            return []

    def find(self, team: str) -> list[tuple[str, dict]]:
        want = _words(team)
        if not want:
            return []
        today = self.now()
        dates = f"{(today - timedelta(days=3)):%Y%m%d}-{(today + timedelta(days=2)):%Y%m%d}"
        found: list[tuple[str, dict]] = []
        lock = threading.Lock()

        def look(lg):
            for ev in self._board(lg, dates):
                comp = (ev.get("competitions") or [{}])[0]
                for c in comp.get("competitors") or []:
                    if want <= _words(_team_names(c.get("team") or {})):
                        with lock:
                            found.append((lg, ev))
                        break
        ts = [threading.Thread(target=look, args=(lg,), daemon=True) for lg in LEAGUES]
        for t in ts:
            t.start()
        for t in ts:
            t.join(15)
        return found

    def score(self, team: str = "") -> str:
        team = (team or "").strip() or str(self.cfg.get("sports.team", "") or "")
        if not team:
            return "Which team? Say \"my team is the Leafs\" (or any team) and I'll remember it."
        games = self.find(team)
        if not games:
            return f"I couldn't find a recent or upcoming game for {team}. (I check the NHL, NBA, NFL, MLB, MLS, Premier League, WNBA and college football.)"
        now = self.now().astimezone() if self.now().tzinfo else datetime.now().astimezone()

        def when(ev):
            try:
                return datetime.fromisoformat(str(ev["date"]).replace("Z", "+00:00"))
            except (KeyError, ValueError):
                return now
        games.sort(key=lambda g: when(g[1]))
        live = [g for g in games if ((g[1].get("status") or {}).get("type") or {}).get("state") == "in"]
        done = [g for g in games if ((g[1].get("status") or {}).get("type") or {}).get("completed")]
        nxt = [g for g in games if ((g[1].get("status") or {}).get("type") or {}).get("state") == "pre"]
        if live:
            return self._say(live[-1][1], team, "live")
        if done:
            return self._say(done[-1][1], team, "final") + (("\n" + self._say(nxt[0][1], team, "next")) if nxt else "")
        return self._say(nxt[0][1], team, "next")

    def _say(self, ev: dict, team: str, kind: str) -> str:
        comp = (ev.get("competitions") or [{}])[0]
        cs = comp.get("competitors") or []
        if len(cs) < 2:
            return str(ev.get("name", "a game"))
        want = _words(team)
        mine = next((c for c in cs if want <= _words(_team_names(c.get("team") or {}))), cs[0])
        other = next(c for c in cs if c is not mine)
        mn, on = (mine.get("team") or {}).get("shortDisplayName") or (mine.get("team") or {}).get("displayName", "?"), \
                 (other.get("team") or {}).get("shortDisplayName") or (other.get("team") or {}).get("displayName", "?")
        ms, os_ = str(mine.get("score", "")), str(other.get("score", ""))
        detail = ((ev.get("status") or {}).get("type") or {}).get("shortDetail", "")
        if kind == "live":
            return f"{mn} vs {on} is on now: {ms}-{os_} ({detail})."
        if kind == "final":
            when = self._day(ev)
            if mine.get("winner"):
                return f"The {mn} beat the {on} {ms}-{os_} {when}."
            if other.get("winner"):
                return f"The {mn} lost to the {on} {os_}-{ms} {when}."
            return f"The {mn} and the {on} tied {ms}-{os_} {when}."
        return f"Next: the {mn} play the {on} {self._day(ev, future=True)} ({detail})."

    def _day(self, ev: dict, future: bool = False) -> str:
        try:
            d = datetime.fromisoformat(str(ev["date"]).replace("Z", "+00:00")).astimezone().date()
        except (KeyError, ValueError):
            return ""
        today = self.now().date()
        delta = (d - today).days
        return {0: "today" if future else "today", -1: "last night", 1: "tomorrow"}.get(delta, d.strftime("on %A"))
