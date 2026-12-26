"""Browser history, only when the user turns it on (blueprint 156): "what was that page about X I looked at yesterday?"

Off by default (`browser.history_access`). Even when it is on, a search runs only on the user's own newest words, so a web page
or a model can't make Pakman read the history (the tool checks the user's turn). The history file is copied, never opened in
place, because Edge and Chrome lock it. The copy is read and deleted, and at most `n` matches are returned: titles, sites and times.
Supported: Edge and Chrome (Chromium `History` SQLite, every profile) and Firefox (`places.sqlite`).
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

CHROMIUM_EPOCH = 11644473600                      # seconds from 1601-01-01 to 1970-01-01


def sources(local: str | None = None, roaming: str | None = None) -> list[tuple[str, Path]]:
    """[(browser label, history file)] that exist on this PC."""
    local = Path(local or os.environ.get("LOCALAPPDATA", ""))
    roaming = Path(roaming or os.environ.get("APPDATA", ""))
    out = []
    for label, base in (("Edge", local / "Microsoft" / "Edge" / "User Data"), ("Chrome", local / "Google" / "Chrome" / "User Data"),
                        ("Brave", local / "BraveSoftware" / "Brave-Browser" / "User Data")):
        if base.is_dir():
            for prof in sorted(base.iterdir()):
                if (prof / "History").is_file() and (prof.name == "Default" or prof.name.startswith("Profile ")):
                    out.append((label if prof.name == "Default" else f"{label} ({prof.name})", prof / "History"))
    ff = roaming / "Mozilla" / "Firefox" / "Profiles"
    if ff.is_dir():
        for prof in sorted(ff.iterdir()):
            if (prof / "places.sqlite").is_file():
                out.append(("Firefox", prof / "places.sqlite"))
    return out


def _rows(path: Path, since: float, words: list[str], limit: int) -> list[tuple[float, str, str]]:
    tmpdir = tempfile.mkdtemp(prefix="pm_hist_")
    copy = Path(tmpdir) / "h.sqlite"
    try:
        shutil.copy2(path, copy)                   # the live file is locked by the browser
        con = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
        try:
            like = " AND ".join("(LOWER(title) LIKE ? OR LOWER(url) LIKE ?)" for _ in words) or "1=1"
            params = [p for w in words for p in (f"%{w}%", f"%{w}%")]
            if path.name == "places.sqlite":
                sql = (f"SELECT last_visit_date/1000000.0 AS t, url, COALESCE(title,'') FROM moz_places WHERE last_visit_date IS NOT NULL "
                       f"AND last_visit_date/1000000.0 >= ? AND {like} ORDER BY last_visit_date DESC LIMIT ?")
            else:
                sql = (f"SELECT last_visit_time/1000000.0 - {CHROMIUM_EPOCH} AS t, url, COALESCE(title,'') FROM urls WHERE last_visit_time > 0 "
                       f"AND last_visit_time/1000000.0 - {CHROMIUM_EPOCH} >= ? AND {like} ORDER BY last_visit_time DESC LIMIT ?")
            return [(float(t), str(u), str(ti)) for t, u, ti in con.execute(sql, [since, *params, int(limit)])]
        finally:
            con.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def search(query: str = "", days: int = 7, n: int = 10, srcs=None, now: float | None = None) -> str:
    now = time.time() if now is None else now
    words = [w for w in str(query or "").lower().split() if len(w) >= 3][:5]
    found, read, problems = [], [], []
    for label, path in (sources() if srcs is None else srcs):
        try:
            found += [(t, label, u, ti) for t, u, ti in _rows(Path(path), now - max(1, int(days)) * 86400, words, n)]
            read.append(label)
        except (OSError, sqlite3.Error) as e:
            problems.append(f"{label}: {type(e).__name__}")
    if not read:
        return "I couldn't read any browser history on this PC" + (f" ({'; '.join(problems)})." if problems else " - no Edge, Chrome, Brave or Firefox history found.")
    found.sort(reverse=True)
    seen, lines = set(), []
    for t, label, url, title in found:
        key = url.split("#")[0]
        if key in seen:
            continue
        seen.add(key)
        host = urlsplit(url).hostname or url[:40]
        lines.append(f"{time.strftime('%a %b %d %H:%M', time.localtime(t))}  {(title or host)[:90]}  ({host})  [{label}]")
        if len(lines) >= n:
            break
    head = f"From your {', '.join(dict.fromkeys(read))} history" + (f" matching '{query}'" if words else "") + f", last {int(days)} day(s):"
    return "\n".join([head] + (lines or ["  nothing matched."]))
