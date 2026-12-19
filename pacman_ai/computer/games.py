"""Steam game discovery and explicit install/uninstall handoff.

Pakman never downloads or executes game binaries itself. It resolves a title through
Steam's public store search and opens Steam's own confirmation flow using a numeric
app id. Guardian approval is enforced by the tool registration in tools.py.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from typing import Callable

STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/"
UA = "Mozilla/5.0 Pakman/3.2"


class GameError(RuntimeError):
    """A game could not be resolved or handed to Steam."""


def _normal(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def search(query: str, limit: int = 5, timeout: float = 12.0) -> list[dict]:
    """Search Steam's official store API and return a small, validated result set."""
    query = str(query or "").strip()
    if not query or len(query) > 100:
        raise GameError("Enter a game name between 1 and 100 characters.")
    limit = max(1, min(int(limit), 10))
    url = STEAM_SEARCH + "?" + urllib.parse.urlencode(
        {"term": query, "l": "english", "cc": "US"}
    )
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=max(2.0, min(float(timeout), 20.0))) as response:
            raw = response.read(512_000)
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - provider/network errors become one safe domain error
        raise GameError(f"Steam store search failed: {type(exc).__name__}: {str(exc)[:160]}") from exc
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise GameError("Steam returned an unexpected search response.")
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        appid, name = item.get("id"), str(item.get("name") or "").strip()
        if isinstance(appid, bool) or not str(appid).isdigit() or not name:
            continue
        out.append({"appid": int(appid), "name": name, "type": str(item.get("type") or "game")})
        if len(out) >= limit:
            break
    return out


def _resolve(query: str, search_fn: Callable[[str, int], list[dict]]) -> dict:
    hits = search_fn(query, 8)
    if not hits:
        raise GameError(f"No Steam store results found for '{query}'.")
    wanted = _normal(query)
    exact = [h for h in hits if _normal(h.get("name", "")) == wanted]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        hits = exact
    elif len(hits) == 1:
        return hits[0]
    choices = "; ".join(f"{h['name']} (Steam app {h['appid']})" for h in hits[:5])
    raise GameError(f"I found multiple possible matches for '{query}'. Choose the exact Steam title: {choices}")


def open_steam_action(appid: int, action: str, *, startfile=None, is_windows: bool | None = None) -> str:
    """Open Steam's native confirmation flow; never manipulates game files directly."""
    if isinstance(appid, bool) or not str(appid).isdigit() or int(appid) <= 0:
        raise GameError("Invalid Steam application id.")
    if action not in ("install", "uninstall"):
        raise GameError("Unsupported Steam action.")
    if is_windows is None:
        is_windows = os.name == "nt"
    if not is_windows:
        raise GameError("Steam game management through Pakman is currently supported on Windows only.")
    opener = startfile or getattr(os, "startfile", None)
    if opener is None:
        raise GameError("Windows could not open Steam's protocol handler.")
    uri = f"steam://{action}/{int(appid)}"
    try:
        opener(uri)
    except OSError as exc:
        raise GameError(f"Could not open Steam. Check that the Steam desktop client is installed: {exc}") from exc
    return uri


def install(query: str, search_fn: Callable[[str, int], list[dict]] = search, open_action: Callable[..., str] = open_steam_action) -> str:
    game = _resolve(query, search_fn)
    open_action(game["appid"], "install")
    return (f"Opened Steam's install flow for {game['name']} (app {game['appid']}). "
            "Steam handles the download and will show its own install confirmation/progress. "
            "Pakman has not claimed the game is installed.")


def uninstall(query: str, search_fn: Callable[[str, int], list[dict]] = search, open_action: Callable[..., str] = open_steam_action) -> str:
    game = _resolve(query, search_fn)
    open_action(game["appid"], "uninstall")
    return (f"Opened Steam's uninstall flow for {game['name']} (app {game['appid']}). "
            "Review Steam's confirmation before removing the game; Pakman has not deleted game files directly.")
