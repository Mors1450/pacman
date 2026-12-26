"""Named window layouts ("save this layout as coding", "restore my coding layout").

Saving records, for each visible window: its program (exe name), a short title, which display it was on (by device name and
number), its rectangle and whether it was maximized. Restoring moves the windows that are open now back to those places and
reads each one back. It does NOT open missing programs (it lists them), and it never closes or resizes anything else.

This is separate from intel/layouts.py, which remembers where buttons were inside apps for the screen agent."""
from __future__ import annotations

import json
import re
import time

from . import displays as D

MAX_WINDOWS = 30


def norm(name: str) -> str:
    n = re.sub(r"[^a-z0-9 _-]", "", str(name or "").strip().lower())
    n = re.sub(r"\s+(?:layout|workspace|setup)$", "", n).strip()
    if not n:
        raise ValueError("give the layout a name, e.g. 'coding'")
    return n[:40]


def match(saved: list[dict], open_windows: list[dict]) -> list[tuple[dict, dict | None]]:
    """Pair each saved window with an open one: same program and title first, then same program (each open window used once)."""
    used: set[int] = set()
    pairs: list[tuple[dict, dict | None]] = []
    for want_exact in (True, False):
        for s in saved:
            if any(p[0] is s for p in pairs):
                continue
            for w in open_windows:
                if w["hwnd"] in used or w["exe"] != s["exe"]:
                    continue
                if want_exact and w["title"] != s["title"]:
                    continue
                used.add(w["hwnd"])
                pairs.append((s, w))
                break
    for s in saved:
        if not any(p[0] is s for p in pairs):
            pairs.append((s, None))
    return pairs


def close_enough(a: tuple, b: tuple, tol: int = 12) -> bool:
    return all(abs(int(x) - int(y)) <= tol for x, y in zip(a, b))


class Workspaces:
    def __init__(self, db, api=None, windows=None):
        self.db = db
        self._api = api
        self._windows = windows                     # tests pass a labelled fake list-of-windows function
        db.script("CREATE TABLE IF NOT EXISTS window_layouts(name TEXT PRIMARY KEY, data TEXT, saved REAL);")

    @property
    def api(self):
        if self._api is None:
            self._api = D.Win32()
        return self._api

    def open_windows(self) -> list[dict]:
        if self._windows is not None:
            return self._windows()
        from . import desktop_win as dw
        out = []
        for hwnd, title in dw._windows():
            exe = dw._proc_name(hwnd)
            if not exe or exe in ("pakman.exe",) or title in ("Program Manager",):
                continue
            state = self.api.window_state(hwnd)
            if state == "minimized":
                continue
            out.append({"hwnd": hwnd, "exe": exe, "title": title[:120], "rect": self.api.window_rect(hwnd), "state": state,
                        "hmonitor": self.api.window_monitor(hwnd)})
        return out[:MAX_WINDOWS]

    def save(self, name: str) -> str:
        key = norm(name)
        ds = D.build(self.api, with_names=False)
        by_h = {d["hmonitor"]: d for d in ds}
        items = []
        for w in self.open_windows():
            d = by_h.get(w["hmonitor"], {})
            items.append({"exe": w["exe"], "title": w["title"], "rect": list(w["rect"]), "state": w["state"],
                          "display": d.get("device", ""), "display_number": d.get("number")})
        if not items:
            raise RuntimeError("no open windows to save")
        self.db.run("INSERT OR REPLACE INTO window_layouts VALUES (?,?,?)", (key, json.dumps(items), time.time()))
        apps = sorted({i["exe"].removesuffix(".exe") for i in items})
        return f"Saved the '{key}' layout: {len(items)} window(s) from {', '.join(apps)} across {len({i['display'] for i in items})} display(s)."

    def list(self) -> str:
        rows = self.db.query("SELECT name, data, saved FROM window_layouts ORDER BY name")
        if not rows:
            return "No saved window layouts yet. Say 'save this layout as coding'."
        return "Saved layouts:\n" + "\n".join(
            f"  {r['name']}: {len(json.loads(r['data']))} window(s), saved {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['saved']))}" for r in rows)

    def delete(self, name: str) -> str:
        key = norm(name)
        if not self.db.one("SELECT 1 AS x FROM window_layouts WHERE name=?", (key,)):
            return f"There's no layout called '{key}'."
        self.db.run("DELETE FROM window_layouts WHERE name=?", (key,))
        return f"Deleted the '{key}' layout."

    def restore(self, name: str) -> str:
        key = norm(name)
        row = self.db.one("SELECT data FROM window_layouts WHERE name=?", (key,))
        if not row:
            raise RuntimeError(f"there's no layout called '{key}'. " + self.list())
        saved = json.loads(row["data"])
        current = {d["device"]: d for d in D.build(self.api, with_names=False)}
        placed, missing, off, failed = [], [], [], []
        for s, w in match(saved, self.open_windows()):
            label = s["exe"].removesuffix(".exe")
            if w is None:
                missing.append(label)
                continue
            if s.get("display") and s["display"] not in current:
                off.append(label)
                continue
            try:
                self.api.place(w["hwnd"], tuple(s["rect"]), s.get("state", "normal"))
                got = self.api.window_rect(w["hwnd"])
                ok = s.get("state") == "maximized" or close_enough(got, s["rect"])
                (placed if ok else failed).append(label)
            except RuntimeError:
                failed.append(label)
        parts = [f"Restored '{key}': {len(placed)} window(s) moved and checked" + (f" ({', '.join(placed)})" if placed else "")]
        if missing:
            parts.append("not open, so not moved: " + ", ".join(sorted(set(missing))))
        if off:
            parts.append("their display isn't connected now: " + ", ".join(sorted(set(off))))
        if failed:
            parts.append("Windows didn't put these where they were: " + ", ".join(failed))
        return ". ".join(parts) + "."
