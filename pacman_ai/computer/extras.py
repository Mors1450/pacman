"""More things Pakman can do for you: Do Not Disturb, bulk rename, screen recording, package tracking, project setup, birthdays."""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


# ------------------------------------------------------------------ Do Not Disturb
def dnd(on: bool) -> str:
    """Windows: turn pop-up notifications off/on (the Settings > Notifications switch). Elsewhere: not supported."""
    if sys.platform != "win32":
        return "Do Not Disturb by voice works on Windows."
    import winreg
    k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\PushNotifications")
    winreg.SetValueEx(k, "ToastEnabled", 0, winreg.REG_DWORD, 0 if on else 1)
    winreg.CloseKey(k)
    return "Do Not Disturb is on: Windows pop-ups are silenced." if on else "Do Not Disturb is off: notifications are back."


# ------------------------------------------------------------------ bulk rename
def plan_rename(folder: str, find: str = "", replace: str = "", prefix: str = "", suffix: str = "", number: bool = False, pattern: str = "*") -> list[tuple[str, str]]:
    d = Path(os.path.expanduser(folder))
    if not d.is_dir():
        raise ValueError(f"{folder} isn't a folder")
    files = sorted(p for p in d.glob(pattern) if p.is_file() and not p.name.startswith("."))
    out, used = [], {p.name for p in files}
    for i, p in enumerate(files, 1):
        stem, ext = p.stem, p.suffix
        if find:
            stem = stem.replace(find, replace)
        stem = f"{prefix}{stem}{suffix}"
        if number:
            stem = f"{stem}-{i:03d}" if stem else f"{i:03d}"
        new = stem + ext
        if new != p.name and new not in used:
            used.add(new)
            out.append((p.name, new))
    return out


def bulk_rename(folder: str, apply: bool = False, **kw) -> str:
    plan = plan_rename(folder, **kw)
    if not plan:
        return "Nothing to rename with those settings."
    shown = "\n".join(f"{a}  ->  {b}" for a, b in plan[:15]) + (f"\n...and {len(plan) - 15} more" if len(plan) > 15 else "")
    if not apply:
        return f"{len(plan)} files would be renamed:\n{shown}"
    d = Path(os.path.expanduser(folder))
    for a, b in plan:
        (d / a).rename(d / b)
    return f"Renamed {len(plan)} files:\n{shown}"


# ------------------------------------------------------------------ screen recording
def record_screen(seconds: int = 10, out_dir: str = "") -> str:
    ff = shutil.which("ffmpeg")
    if not ff:
        return "Screen recording needs ffmpeg (winget install ffmpeg). Install it once and ask again."
    seconds = max(1, min(int(seconds), 120))
    d = Path(out_dir or os.path.join(os.path.expanduser("~"), "Videos", "Pakman"))
    d.mkdir(parents=True, exist_ok=True)
    out = d / time.strftime("screen-%Y%m%d-%H%M%S.mp4")
    src = ["-f", "gdigrab", "-framerate", "20", "-i", "desktop"] if sys.platform == "win32" else ["-f", "x11grab", "-framerate", "20", "-i", os.environ.get("DISPLAY", ":0")]
    r = subprocess.run([ff, "-y", *src, "-t", str(seconds), "-pix_fmt", "yuv420p", str(out)], capture_output=True, text=True, timeout=seconds + 30)
    return f"Recorded {seconds}s to {out}" if r.returncode == 0 and out.exists() else "Recording failed: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1][:160]


# ------------------------------------------------------------------ package tracking
def tracking_url(number: str) -> tuple[str, str]:
    n = re.sub(r"\s+", "", str(number)).upper()
    if re.fullmatch(r"1Z[0-9A-Z]{16}", n):
        return "UPS", f"https://www.ups.com/track?tracknum={n}"
    if re.fullmatch(r"9\d{19,21}|\d{20,22}", n) or re.fullmatch(r"[A-Z]{2}\d{9}US", n):
        return "USPS", f"https://tools.usps.com/go/TrackConfirmAction?tLabels={n}"
    if re.fullmatch(r"\d{12}|\d{15}", n):
        return "FedEx", f"https://www.fedex.com/fedextrack/?trknbr={n}"
    if re.fullmatch(r"\d{10}", n):
        return "DHL", f"https://www.dhl.com/en/express/tracking.html?AWB={n}"
    return "unknown", f"https://www.google.com/search?q={n}+tracking"


# ------------------------------------------------------------------ project setup
def project_setup_plan(path: str) -> list[str]:
    d = Path(os.path.expanduser(path))
    cmds = []
    if (d / "requirements.txt").exists():
        cmds.append("python -m pip install -r requirements.txt")
    if (d / "pyproject.toml").exists() and not (d / "requirements.txt").exists():
        cmds.append("python -m pip install -e .")
    if (d / "package.json").exists():
        cmds.append("npm install")
    if (d / "Cargo.toml").exists():
        cmds.append("cargo build")
    if (d / "go.mod").exists():
        cmds.append("go mod download")
    return cmds


# ------------------------------------------------------------------ birthdays
def _parse_day(text: str) -> tuple[int, int]:
    t = text.strip().lower()
    months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3})", t) or None
    if m and m.group(2) in months:
        return months.index(m.group(2)) + 1, int(m.group(1))
    m = re.search(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2})", t)
    if m and m.group(1) in months:
        return months.index(m.group(1)) + 1, int(m.group(2))
    m = re.fullmatch(r"(?:\d{4}-)?(\d{1,2})[-/](\d{1,2})(?:[-/]\d{2,4})?", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    raise ValueError("I couldn't read that date. Say it like '3 March' or 'March 3'.")


class Birthdays:
    def __init__(self, db):
        self.db = db
        db.run("CREATE TABLE IF NOT EXISTS birthdays(name TEXT PRIMARY KEY, month INTEGER, day INTEGER)")

    def add(self, name: str, when: str) -> str:
        mo, d = _parse_day(when)
        dt.date(2024, mo, d)
        self.db.run("INSERT OR REPLACE INTO birthdays(name,month,day) VALUES (?,?,?)", (name.strip().title(), mo, d))
        return f"Got it: {name.strip().title()}'s birthday is {dt.date(2024, mo, d):%B} {d}."

    def upcoming(self, days: int = 30, today: dt.date | None = None) -> list[tuple[str, int]]:
        today = today or dt.date.today()
        out = []
        for r in self.db.query("SELECT * FROM birthdays"):
            try:
                nxt = dt.date(today.year, r["month"], r["day"])
            except ValueError:
                continue
            if nxt < today:
                nxt = nxt.replace(year=today.year + 1)
            gap = (nxt - today).days
            if gap <= days:
                out.append((r["name"], gap))
        return sorted(out, key=lambda x: x[1])

    def text(self, days: int = 30) -> str:
        u = self.upcoming(days)
        if not u:
            return f"No birthdays in the next {days} days."
        return "\n".join(f"{n}: " + ("today!" if g == 0 else "tomorrow" if g == 1 else f"in {g} days") for n, g in u)
