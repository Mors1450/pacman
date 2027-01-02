"""Everyday file requests, each one checked: open a file by name, show it in its folder, how big a folder is, what's in a
zip, make a copy of a file, bring back something Pakman deleted, and the newest file of a kind.

Names: a bare name ('report.pdf') is found in your usual folders (computer/filesystem.find_named: one match is used, none or
several are said - never guessed); folder words (downloads, desktop...) mean Windows' real folders (maybe in OneDrive).
Opening something that RUNS (an .exe, script, shortcut...) is marked so the approval says so; Pakman never opens those
without asking."""
from __future__ import annotations

import os
import re
import shutil
import time
import zipfile
from pathlib import Path

RUNS_CODE = {".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
             ".wsh", ".scr", ".pif", ".lnk", ".url", ".hta", ".reg", ".jar", ".cpl", ".msc", ".application", ".appref-ms", ".inf"}
KINDS = {
    "word": (".docx", ".doc"), "word document": (".docx", ".doc"), "document": (".docx", ".doc", ".pdf", ".odt", ".rtf", ".txt"),
    "pdf": (".pdf",), "excel": (".xlsx", ".xls", ".xlsm", ".csv"), "spreadsheet": (".xlsx", ".xls", ".xlsm", ".csv"),
    "powerpoint": (".pptx", ".ppt"), "presentation": (".pptx", ".ppt"), "photo": (".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif"),
    "picture": (".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif", ".bmp"), "screenshot": (".png", ".jpg"),
    "video": (".mp4", ".mov", ".mkv", ".avi", ".webm"), "song": (".mp3", ".m4a", ".flac", ".wav"), "zip": (".zip",),
    "text file": (".txt", ".md"), "file": (),
}


def place(name: str) -> Path:
    """A file/folder the user named: a folder word, a path, or a bare name found in the usual folders."""
    from . import desk
    from .filesystem import find_named
    key = str(name or "").strip().strip('"').rstrip("/\\")
    if key.lower() in desk.FOLDERS:
        return desk.folder_path(key.lower())
    return find_named(key)


def runs_code(name: str) -> bool:
    try:
        p = place(name)
    except Exception:  # noqa: BLE001
        p = Path(str(name or ""))
    return p.suffix.lower() in RUNS_CODE


def _wait_window(words: list[str], seconds: float, windows=None) -> str:
    if windows is None:
        from ..winapp import desktop_win
        windows = desktop_win._windows
    end = time.time() + seconds
    words = [w.lower() for w in words if w]
    while True:
        hit = next((t for _h, t in windows() if any(w in t.lower() for w in words)), "")
        if hit or time.time() >= end:
            return hit
        time.sleep(0.25)


def find_by_words(words: str, depth: int = 3, limit: int = 30000) -> list[Path]:
    """Files in your usual folders whose NAME contains every word you said ('my resume' -> 'Resume 2026.docx'), newest first.
    Shortcuts, temp and hidden files are left out."""
    from ..paths import known_folder
    from .filesystem import SEARCH_FOLDERS
    want = [w for w in re.findall(r"[a-z0-9]+", str(words or "").lower()) if w not in ("my", "the", "a", "file", "document", "doc")]
    if not want:
        return []
    hits, seen = [], 0
    for f in SEARCH_FOLDERS:
        try:
            base = known_folder(f)
        except Exception:  # noqa: BLE001
            continue
        stack = [(base, 0)] if base.is_dir() else []
        while stack and seen < limit:
            d, lvl = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                seen += 1
                n = e.name.lower()
                if n.startswith((".", "~$")) or n.endswith((".lnk", ".tmp", ".ini")) or n in ("node_modules", "$recycle.bin"):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if lvl < depth:
                        stack.append((Path(e.path), lvl + 1))
                elif all(w in n for w in want):
                    hits.append(Path(e.path))
    return sorted(set(hits), key=lambda q: -q.stat().st_mtime)


def find_and_open(words: str, start=None, windows=None, finder=None) -> str:
    """'find my resume and open it': exactly one file named like that is opened (and checked); several are listed for you
    to choose - Pakman never guesses between two files."""
    hits = (finder or find_by_words)(words)
    if not hits:
        raise FileNotFoundError(f"I couldn't find a file named like '{words}' in your Desktop, Documents, Downloads, Pictures, "
                                "Music or Videos")
    if len(hits) > 1:
        raise RuntimeError(f"{len(hits)} files are named like '{words}': " + "; ".join(str(h) for h in hits[:6])
                           + " - say which one (e.g. 'open " + hits[0].name + "')")
    return open_file(str(hits[0]), start, windows)


def open_file(name: str, start=None, windows=None, wait: float = 8.0) -> str:
    p = place(name)
    if not p.exists():
        raise FileNotFoundError(f"{p} doesn't exist")
    (start or os.startfile)(str(p))                                   # noqa: S606 - the file the user named
    shown = _wait_window([p.stem, p.name], wait, windows) if p.is_file() else _wait_window([p.name], wait, windows)
    if shown:
        return f"Opened {p} - it's on screen in '{shown}'."
    return (f"I asked Windows to open {p}, but I don't see a window for it yet (some apps open it in a tab or in a window "
            "with a different title).")


def reveal(name: str, run=None, windows=None, wait: float = 10.0) -> str:
    """Open the file's folder in File Explorer with the file selected (it is not opened)."""
    import subprocess
    p = place(name)
    if p.is_dir():
        # "show me that folder" / "open that folder in Explorer": a model picks reveal for both (measured, qwen2.5:7b, CI run
        # 53148897136). Highlighting it in its parent left the folder's files out of sight, so a folder is OPENED; its
        # location is in the address bar and in this reply.
        (run or subprocess.Popen)(["explorer", str(p)])
        shown = _wait_window([p.name or str(p)], wait, windows)
        if shown:
            return f"Opened the folder {p.name or p} in File Explorer ('{shown}'). It's in {p.parent}."
        return f"{p.name or p} is in {p.parent}. I asked Explorer to open it but didn't see the window yet."
    (run or subprocess.Popen)(["explorer", "/select,", str(p)])
    shown = _wait_window([p.parent.name or str(p.parent)], wait, windows)
    if shown:
        return f"{p.name} is in {p.parent} - Explorer is showing it, highlighted ('{shown}')."
    return f"{p.name} is in {p.parent}. I asked Explorer to show it but didn't see the window yet."


def folder_size(name: str, limit: int = 200_000) -> str:
    from ..util import human_bytes
    p = place(name)
    if not p.is_dir():
        return f"{p.name} is a file of {human_bytes(p.stat().st_size)}."
    from ..winapp import cloudfiles
    total = files = folders = cloud = 0
    biggest: list[tuple[int, str]] = []
    for root, dirs, names in os.walk(p, followlinks=False):
        dirs[:] = [d for d in dirs if not cloudfiles.is_link(os.path.join(root, d))]   # junctions too, not just symlinks
        folders += len(dirs)
        for n in names:
            f = Path(root, n)
            try:
                if cloudfiles.is_link(f):
                    continue
                st = f.stat()
                size = st.st_size
            except OSError:
                continue
            if cloudfiles.online_only(st):
                cloud += size                            # in OneDrive, not on this PC
            total += size
            files += 1
            biggest.append((size, str(f.relative_to(p))))
            if files >= limit:
                break
        if files >= limit:
            break
    biggest = sorted(biggest, reverse=True)[:3]
    more = f" (stopped counting at {limit:,} files)" if files >= limit else ""
    top = ("; biggest: " + ", ".join(f"{n} ({human_bytes(s)})" for s, n in biggest)) if biggest else ""
    online = (f" {human_bytes(cloud)} of that is online-only in OneDrive and uses no space on this PC." if cloud else "")
    return f"{p} holds {human_bytes(total)} in {files:,} file(s) and {folders:,} folder(s){more}{top}.{online}"


def zip_list(name: str, n: int = 30) -> str:
    from ..util import human_bytes
    p = place(name)
    try:
        with zipfile.ZipFile(p) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
    except zipfile.BadZipFile:
        raise ValueError(f"{p.name} isn't a valid zip") from None
    total = sum(i.file_size for i in infos)
    lines = [f"{p.name} holds {len(infos)} file(s), {human_bytes(total)} unpacked:"]
    lines += [f"  {i.filename} ({human_bytes(i.file_size)})" for i in infos[:n]]
    if len(infos) > n:
        lines.append(f"  (+{len(infos) - n} more)")
    return "\n".join(lines) + "\nSay 'unzip " + p.name + "' to extract it into a new folder."


def duplicate(name: str) -> str:
    """'make a copy of report.pdf': 'report - Copy.pdf' next to it, like Explorer (then ' (2)'...). Checked."""
    p = place(name)
    if not p.exists():
        raise FileNotFoundError(f"{p} doesn't exist")
    stem, suf = (p.stem, p.suffix) if p.is_file() else (p.name, "")
    d, n = p.with_name(f"{stem} - Copy{suf}"), 2
    while d.exists():
        d, n = p.with_name(f"{stem} - Copy ({n}){suf}"), n + 1
    if p.is_dir():
        shutil.copytree(p, d, symlinks=True)
        ok = d.is_dir()
    else:
        shutil.copy2(p, d)
        ok = d.is_file() and d.stat().st_size == p.stat().st_size
    if not ok:
        raise OSError(f"the copy didn't come out right: check {d}")
    return f"Made a copy: {d} (checked)."


def _trash_items(trash: Path) -> list[tuple[Path, Path]]:
    """[(item in trash, where it came from)], newest first."""
    out = []
    for slot in sorted((s for s in trash.iterdir() if s.is_dir()), key=lambda s: s.name, reverse=True) if trash.is_dir() else []:
        for origin in slot.glob("*.origin"):
            item = slot / origin.name[:-len(".origin")]
            if item.exists():
                try:
                    out.append((item, Path(origin.read_text(encoding="utf-8").strip())))
                except OSError:
                    continue
    return out


def restore(trash: Path, name: str = "") -> str:
    """Bring back something Pakman deleted (fs.delete moves things to its own trash): the newest by that name, or the
    newest of all. Never overwrites: if the old place is taken, it comes back as '<name> (restored)'. Checked."""
    items = _trash_items(Path(trash))
    if name:
        want = str(name).strip().strip('"').lower()
        items = [x for x in items if x[0].name.lower() == want or x[0].stem.lower() == want]
    if not items:
        return ("Nothing by that name is in Pakman's trash." if name else "Pakman's trash is empty.") + \
            " (Things deleted in File Explorer are in the Windows Recycle Bin - restore them from there.)"
    item, origin = items[0]
    dest = origin
    if dest.exists():
        stem, suf = (dest.stem, dest.suffix) if item.is_file() else (dest.name, "")
        dest, n = dest.with_name(f"{stem} (restored){suf}"), 2
        while dest.exists():
            dest, n = origin.with_name(f"{stem} (restored {n}){suf}"), n + 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(item), str(dest))
    if not dest.exists() or item.exists():
        raise OSError(f"the restore didn't take: check {dest}")
    try:
        (item.parent / (item.name + ".origin")).unlink()
        if not any(item.parent.iterdir()):
            item.parent.rmdir()
    except OSError:
        pass
    return f"Restored {dest} (checked: it's back" + (", under a new name because the old place was taken)" if dest != origin else ")") + "."


def newest(kind: str = "file", folder: str = "") -> Path:
    from . import desk
    k = str(kind or "file").strip().lower().removesuffix("s") if str(kind or "").lower() not in KINDS else str(kind).lower()
    if k not in KINDS:
        raise ValueError(f"I don't know which files '{kind}' means")
    exts = KINDS[k]
    folders = [place(folder)] if folder else [desk.folder_path(f) for f in ("documents", "desktop", "downloads")]
    best = None
    for f in folders:
        if not f.is_dir():
            continue
        for root, dirs, names in os.walk(f, followlinks=False):
            if Path(root).relative_to(f).parts.__len__() >= 3:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for n in names:
                if n.startswith(("~$", ".")) or (exts and Path(n).suffix.lower() not in exts):
                    continue
                q = Path(root, n)
                try:
                    m = q.stat().st_mtime
                except OSError:
                    continue
                if best is None or m > best[0]:
                    best = (m, q)
    if best is None:
        raise FileNotFoundError(f"I found no {kind} in " + ", ".join(str(f) for f in folders))
    return best[1]


def find_kind(kind: str, folder: str = "", limit: int = 40) -> str:
    """'find all excel files': files of one kind in a folder or in Desktop/Documents/Downloads (3 levels), newest first."""
    from . import desk
    from .organize import kind_exts
    k = str(kind or "").strip().lower()
    exts = KINDS.get(k) or KINDS.get(k.removesuffix("s")) or KINDS.get(k.removesuffix(" files")) or kind_exts(k)
    folders = [place(folder)] if folder else [desk.folder_path(f) for f in ("desktop", "documents", "downloads")]
    hits = []
    for f in folders:
        if not f.is_dir():
            continue
        for root, dirs, names in os.walk(f, followlinks=False):
            if len(Path(root).relative_to(f).parts) >= 3:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for n in names:
                if not n.startswith(("~$", ".")) and Path(n).suffix.lower() in exts:
                    q = Path(root, n)
                    try:
                        hits.append((q.stat().st_mtime, q))
                    except OSError:
                        pass
    if not hits:
        return f"I found no {kind} in " + ", ".join(str(f) for f in folders) + "."
    hits.sort(reverse=True)
    lines = [f"{len(hits)} {kind} found (newest first):"] + [f"  {q}" for _m, q in hits[:limit]]
    if len(hits) > limit:
        lines.append(f"  (+{len(hits) - limit} more)")
    return "\n".join(lines)


def trash_list(trash: Path, n: int = 25) -> str:
    """What Pakman has deleted (its own trash, newest first) and where each came from."""
    items = _trash_items(Path(trash))
    if not items:
        return "Pakman's trash is empty. (Things you deleted yourself are in the Windows Recycle Bin - say 'open the recycle bin'.)"
    lines = [f"Pakman's trash ({len(items)} item(s), newest first) - say 'restore <name>' to bring one back:"]
    for item, origin in items[:n]:
        slot = item.parent.name
        when = f"{slot[:4]}-{slot[4:6]}-{slot[6:8]} {slot[9:11]}:{slot[11:13]}" if len(slot) >= 13 else slot
        lines.append(f"  {item.name} - deleted {when}, from {origin.parent}")
    if len(items) > n:
        lines.append(f"  (+{len(items) - n} more)")
    return "\n".join(lines)
