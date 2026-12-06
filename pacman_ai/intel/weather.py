"""Weather: "what's the weather", "is it going to rain tomorrow", "do I need a jacket".

Uses wttr.in (free, no key). The place is Settings > "Weather for (city)", or the city you name; with neither, wttr.in guesses from
your internet connection (and says which place it used, so a wrong guess is obvious)."""
from __future__ import annotations

import json
import urllib.parse

from ..computer import web


def _pick(day: dict, key: str) -> str:
    hourly = day.get("hourly") or []
    mid = hourly[len(hourly) // 2] if hourly else {}
    if key == "desc":
        return ((mid.get("weatherDesc") or [{}])[0].get("value") or "").strip()
    if key == "rain":
        return str(max((int(h.get("chanceofrain") or 0) for h in hourly), default=0))
    if key == "snow":
        return str(max((int(h.get("chanceofsnow") or 0) for h in hourly), default=0))
    return ""


def forecast(cfg, when: str = "today", place: str = "", fetch=None) -> str:
    fetch = fetch or web.fetch
    loc = (place or cfg.get("briefing.weather_location") or "").strip()
    url = "https://wttr.in/" + urllib.parse.quote(loc) + "?format=j1"
    try:
        _u, status, _h, raw = fetch(url, timeout=8)
        d = json.loads(raw)
    except Exception as e:  # noqa: BLE001
        return f"I couldn't get the weather right now ({type(e).__name__}). Check the internet connection."
    area = (d.get("nearest_area") or [{}])[0]
    name = ((area.get("areaName") or [{}])[0].get("value") or loc or "your area").strip()
    cur = (d.get("current_condition") or [{}])[0]
    days = d.get("weather") or []
    w = str(when or "today").lower()
    idx = 1 if "tomorrow" in w else 0
    out = []
    if idx == 0 and cur:
        desc = ((cur.get("weatherDesc") or [{}])[0].get("value") or "").strip()
        out.append(f"{name} now: {desc}, {cur.get('temp_C')}°C (feels like {cur.get('FeelsLikeC')}°C).")
    if len(days) > idx:
        day = days[idx]
        rain, snow = int(_pick(day, "rain")), int(_pick(day, "snow"))
        wet = f"{rain}% chance of rain" + (f", {snow}% chance of snow" if snow >= 20 else "")
        out.append(f"{'Tomorrow' if idx else 'Today'}: {_pick(day, 'desc').lower() or 'mixed'}, high {day.get('maxtempC')}°C, low {day.get('mintempC')}°C, {wet}.")
        lo = int(day.get("mintempC") or 0)
        tips = []
        if max(rain, snow) >= 50:
            tips.append("bring an umbrella" if rain >= snow else "boots for the snow")
        if lo <= 5:
            tips.append("wear a warm jacket" if lo <= -5 else "a jacket")
        if tips:
            out.append("Tip: " + " and ".join(tips) + ".")
    return " ".join(out) or "No weather came back for that place."
