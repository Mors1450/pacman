"""Organize a folder ("organize my Downloads"): loose files go into Documents / Images / Videos / Music / Archives / Installers /
Code subfolders by type. Preview by default; applying moves files (never deletes, never overwrites), checks every move, and keeps
a record so it can be undone. Skips files still downloading or in use, hidden files, and existing folders."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from .. import paths

CATEGORIES = {
    "Documents": (".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".md", ".epub"),
    "Images": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".svg", ".tif", ".tiff"),
    "Videos": (".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv"),
    "Music": (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"),
    "Archives": (".zip", ".7z", ".rar", ".tar", ".gz", ".iso"),
    "Installers": (".exe", ".msi", ".msix", ".appx"),
    "Code": (".py", ".js", ".ts", ".html", ".css", ".json", ".ipynb", ".java", ".c", ".cpp", ".cs"),
}
IN_PROGRESS = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload")
RECENT_S = 120.0
MAX_FILES = 2000


def _category(p: Path) -> str | None:
    ext = p.suffix.lower()
    return next((c for c, exts in CATEGORIES.items() if ext in exts), None)


def _hidden(p: Path) -> bool:
    if p.name.startswith((".", "~$")) or p.name.lower() in ("desktop.ini", "thumbs.db"):
        return True
    attrs = getattr(p.stat(), "st_file_attributes", 0)
    return bool(attrs & 0x2 or attrs & 0x4)                       # FILE_ATTRIBUTE_HIDDEN / SYSTEM


def plan(folder: str | Path, now: float | None = None) -> dict:
    """{'folder', 'moves': [(src, dest_dir_name)], 'skipped': {reason: n}} - reads only."""
    root = Path(folder)
    if not root.is_dir():
        raise NotADirectoryError(f"{root} isn't a folder.")
    now = time.time() if now is None else now
    moves, skipped = [], {"still downloading": 0, "in use (changed in the last 2 minutes)": 0, "hidden/system": 0, "other types": 0}
    for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if p.is_symlink() or not p.is_file():
            continue
        if p.suffix.lower() in IN_PROGRESS:
            skipped["still downloading"] += 1
            continue
        try:
            if _hidden(p):
                skipped["hidden/system"] += 1
                continue
            if now - p.stat().st_mtime < RECENT_S:
                skipped["in use (changed in the last 2 minutes)"] += 1
                continue
        except OSError:
            continue
        cat = _category(p)
        if cat is None:
            skipped["other types"] += 1
            continue
        moves.append((str(p), cat))
        if len(moves) >= MAX_FILES:
            break
    return {"folder": str(root), "moves": moves, "skipped": {k: v for k, v in skipped.items() if v}}


def describe(pl: dict) -> str:
    if not pl["moves"]:
        return f"Nothing to organize in {pl['folder']}." + (" Skipped: " + ", ".join(f"{v} {k}" for k, v in pl["skipped"].items()) if pl["skipped"] else "")
    by = {}
    for _src, cat in pl["moves"]:
        by[cat] = by.get(cat, 0) + 1
    lines = [f"Organizing {pl['folder']} would move {len(pl['moves'])} file(s):"]
    lines += [f"  {cat}: {n}" for cat, n in sorted(by.items())]
    if pl["skipped"]:
        lines.append("Left where they are: " + ", ".join(f"{v} {k}" for k, v in pl["skipped"].items()) + ".")
    return "\n".join(lines)


def _free(dest: Path) -> Path:
    if not dest.exists():
        return dest
    n = 2
    while True:
        cand = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
        if not cand.exists():
            return cand
        n += 1


def _records() -> Path:
    return paths.sub("organize")


def apply(folder: str | Path, now: float | None = None) -> str:
    pl = plan(folder, now)
    if not pl["moves"]:
        return describe(pl)
    root = Path(pl["folder"])
    done, failed = [], []
    for src, cat in pl["moves"]:
        s = Path(src)
        d = _free(root / cat / s.name)
        try:
            d.parent.mkdir(exist_ok=True)
            shutil.move(str(s), str(d))
            if d.is_file() and not s.exists():                     # verify: arrived, and gone from where it was
                done.append({"from": str(s), "to": str(d)})
            else:
                failed.append(s.name)
        except OSError as e:
            failed.append(f"{s.name} ({e.strerror or e})")
    rec = _records() / f"{int(time.time() * 1000)}.json"
    rec.write_text(json.dumps({"folder": str(root), "moves": done}, indent=1), encoding="utf-8")
    by = {}
    for m in done:
        cat = Path(m["to"]).parent.name
        by[cat] = by.get(cat, 0) + 1
    out = f"Moved {len(done)} file(s) in {root}: " + ", ".join(f"{n} to {c}" for c, n in sorted(by.items())) + ". Each move was checked."
    if failed:
        out += f" Couldn't move {len(failed)}: " + ", ".join(failed[:8])
    return out + " Say 'undo the organize' to put them back."


def undo() -> str:
    recs = sorted(_records().glob("*.json"))
    if not recs:
        return "There's no organize to undo."
    rec = recs[-1]
    data = json.loads(rec.read_text(encoding="utf-8"))
    back, missing = 0, []
    for m in reversed(data.get("moves", [])):
        d, s = Path(m["to"]), Path(m["from"])
        if not d.is_file():
            missing.append(d.name)
            continue
        target = _free(s)
        shutil.move(str(d), str(target))
        back += target.is_file()
    for cat in CATEGORIES:                                          # remove category folders the organize left empty
        sub = Path(data.get("folder", "")) / cat
        try:
            if sub.is_dir() and not any(sub.iterdir()):
                sub.rmdir()
        except OSError:
            pass
    rec.rename(rec.with_suffix(".undone"))
    return f"Put {back} file(s) back in {data.get('folder')}." + (f" {len(missing)} had been moved or deleted since: {', '.join(missing[:8])}." if missing else "")


# ------------------------------------------------------------------ "move all PDFs from Downloads to Documents"
KIND_WORDS = {
    "pdf": (".pdf",), "pdfs": (".pdf",), "word document": (".doc", ".docx"), "word documents": (".doc", ".docx"),
    "word files": (".doc", ".docx"), "spreadsheet": (".xls", ".xlsx", ".csv"), "spreadsheets": (".xls", ".xlsx", ".csv"),
    "excel files": (".xls", ".xlsx", ".xlsm"), "presentation": (".ppt", ".pptx"), "presentations": (".ppt", ".pptx"),
    "powerpoints": (".ppt", ".pptx"), "text files": (".txt", ".md"), "photo": CATEGORIES["Images"], "photos": CATEGORIES["Images"],
    "pictures": CATEGORIES["Images"], "images": CATEGORIES["Images"], "screenshots": (".png", ".jpg", ".jpeg"),
    "videos": CATEGORIES["Videos"], "movies": CATEGORIES["Videos"], "music": CATEGORIES["Music"], "songs": CATEGORIES["Music"],
    "documents": CATEGORIES["Documents"], "docs": CATEGORIES["Documents"], "zips": (".zip",), "zip files": (".zip",),
    "archives": CATEGORIES["Archives"], "installers": CATEGORIES["Installers"], "setup files": CATEGORIES["Installers"],
}


def kind_exts(kind: str) -> tuple[str, ...]:
    k = re.sub(r"\s+", " ", str(kind or "").strip().lower()).removeprefix("all ").removeprefix("my ").removeprefix("the ")
    k = k.removesuffix(" files") if k.removesuffix(" files") in KIND_WORDS and k not in KIND_WORDS else k
    if k in KIND_WORDS:
        return KIND_WORDS[k]
    known = {e.lstrip(".") for exts in CATEGORIES.values() for e in exts}
    m = re.fullmatch(r"\*?\.([a-z0-9]{1,8})(?: files?)?|([a-z0-9]{1,8}) files?|([a-z0-9]{2,8}?)s?", k)
    if m:
        ext = m.group(1) or m.group(2) or m.group(3)
        if m.group(1) or (m.group(2) and ext not in ("all", "the", "my", "new", "old")) or ext in known:
            return ("." + ext,)
    raise ValueError(f"I don't know which files '{kind}' means - say e.g. 'PDFs', 'photos', or '.docx files'")


def plan_kind(kind: str, src: str | Path, dst: str | Path, now: float | None = None) -> dict:
    exts = kind_exts(kind)
    s, d = Path(src), Path(dst)
    if not s.is_dir():
        raise NotADirectoryError(f"{s} isn't a folder.")
    if d.resolve() == s.resolve():
        raise ValueError("that's the same folder")
    now = time.time() if now is None else now
    moves, skipped = [], {"still downloading": 0, "in use (changed in the last 2 minutes)": 0, "hidden/system": 0}
    for p in sorted(s.iterdir(), key=lambda x: x.name.lower()):
        if p.is_symlink() or not p.is_file() or p.suffix.lower() not in exts:
            continue
        try:
            if _hidden(p):
                skipped["hidden/system"] += 1
                continue
            if now - p.stat().st_mtime < RECENT_S:
                skipped["in use (changed in the last 2 minutes)"] += 1
                continue
        except OSError:
            continue
        moves.append(str(p))
        if len(moves) >= MAX_FILES:
            break
    return {"kind": kind, "exts": exts, "from": str(s), "to": str(d), "moves": moves, "skipped": {k: v for k, v in skipped.items() if v}}


def move_kind(kind: str, src: str | Path, dst: str | Path, now: float | None = None) -> str:
    """Move the top-level files of one kind from one folder to another (never overwrites: a clash gets ' (2)'), check
    every move, and keep a record so 'undo the organize' puts them back."""
    pl = plan_kind(kind, src, dst, now)
    if not pl["moves"]:
        return (f"There are no {kind} in {pl['from']} to move." +
                (" Left alone: " + ", ".join(f"{v} {k}" for k, v in pl["skipped"].items()) + "." if pl["skipped"] else ""))
    dest = Path(pl["to"])
    dest.mkdir(parents=True, exist_ok=True)
    done, failed = [], []
    for src_path in pl["moves"]:
        sp = Path(src_path)
        dp = _free(dest / sp.name)
        try:
            shutil.move(str(sp), str(dp))
            if dp.is_file() and not sp.exists():
                done.append({"from": str(sp), "to": str(dp)})
            else:
                failed.append(sp.name)
        except OSError as e:
            failed.append(f"{sp.name} ({e.strerror or e})")
    rec = _records() / f"{int(time.time() * 1000)}.json"
    rec.write_text(json.dumps({"folder": pl["from"], "moves": done}, indent=1), encoding="utf-8")
    out = f"Moved {len(done)} {kind} from {pl['from']} to {dest}; each move was checked."
    if failed:
        out += f" Couldn't move {len(failed)}: " + ", ".join(failed[:8]) + "."
    if pl["skipped"]:
        out += " Left alone: " + ", ".join(f"{v} {k}" for k, v in pl["skipped"].items()) + "."
    return out + " Say 'undo the organize' to put them back."
