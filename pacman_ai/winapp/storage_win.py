"""Storage: drives and free space, the largest files in a folder, duplicate-file candidates, Recycle Bin status, a cleanup
PROPOSAL, and moving exact files you approved to the Recycle Bin.

Nothing is ever deleted automatically. The proposal only lists candidates. `recycle()` moves only the exact paths it is given
(after the Guardian has asked you, risk 3) to the Windows Recycle Bin, so you can restore them from there.

Windows APIs (ctypes): GetLogicalDrives / GetDriveTypeW / GetVolumeInformationW for drives, SHQueryRecycleBinW for the Recycle
Bin, SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO | FOF_WANTNUKEWARNING) to recycle. Recycling is refused unless the item is on a
local fixed drive whose Recycle Bin answers; with FOF_WANTNUKEWARNING Windows itself warns before anything would be deleted
permanently (for example a file bigger than the Recycle Bin allows), so "recycle" never silently becomes "delete".

Folder scans skip reparse points (symlinks, junctions) so they can't loop or wander into other drives, and stop at a deadline."""
from __future__ import annotations

import ctypes
import hashlib
import heapq
import os
import shutil
import stat
import time
from pathlib import Path

from ..util import human_bytes
from ..paths import expand as _expand

DRIVE_TYPES = {2: "removable", 3: "fixed", 4: "network", 5: "CD/DVD", 6: "RAM disk"}
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
MAX_RECYCLE = 50
KNOWN_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "OneDrive", "AppData")


# ================================================================================================ Windows layer
class Win:
    """ctypes calls. Tests pass a labelled fake with the same methods."""

    def __init__(self):
        from . import winps
        winps.need_windows()
        from ctypes import wintypes as w
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k.GetDriveTypeW.argtypes = [w.LPCWSTR]
        self.k.GetVolumeInformationW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD),
                                                 ctypes.POINTER(w.DWORD), w.LPWSTR, w.DWORD]
        self.sh = ctypes.WinDLL("shell32")
        self.sh.SHQueryRecycleBinW.argtypes = [w.LPCWSTR, ctypes.c_void_p]
        self.sh.SHQueryRecycleBinW.restype = ctypes.c_long
        self.sh.SHFileOperationW.argtypes = [ctypes.c_void_p]
        pack = {"_pack_": 1} if ctypes.sizeof(ctypes.c_void_p) == 4 else {}      # shellapi.h packs these to 1 on 32-bit only

        self.RB = type("SHQUERYRBINFO", (ctypes.Structure,), {**pack, "_fields_": [
            ("cbSize", w.DWORD), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]})
        self.OP = type("SHFILEOPSTRUCTW", (ctypes.Structure,), {**pack, "_fields_": [
            ("hwnd", w.HWND), ("wFunc", w.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", w.BOOL), ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", w.LPCWSTR)]})

    def drives(self) -> list[dict]:
        mask = self.k.GetLogicalDrives()
        out = []
        for i in range(26):
            if not mask & (1 << i):
                continue
            root = f"{chr(65 + i)}:\\"
            kind = int(self.k.GetDriveTypeW(root))
            label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
            ok = self.k.GetVolumeInformationW(root, label, 261, None, None, None, fs, 261)
            total = free = None
            if ok:
                try:
                    du = shutil.disk_usage(root)
                    total, free = du.total, du.free
                except OSError:
                    pass
            out.append({"root": root, "type": DRIVE_TYPES.get(kind, "unknown"), "label": label.value if ok else "",
                        "filesystem": fs.value if ok else "", "total": total, "free": free, "ready": bool(ok)})
        return out

    def recycle_bin(self, root: str | None = None) -> dict | None:
        info = self.RB(cbSize=ctypes.sizeof(self.RB))
        hr = self.sh.SHQueryRecycleBinW(root, ctypes.byref(info))
        if hr != 0:
            return None
        return {"bytes": int(info.i64Size), "items": int(info.i64NumItems)}

    def drive_type(self, root: str) -> str:
        return DRIVE_TYPES.get(int(self.k.GetDriveTypeW(root)), "unknown")

    def to_recycle_bin(self, path: str) -> tuple[int, bool]:
        buf = ctypes.create_unicode_buffer(path + "\0")                 # pFrom is a double-NUL-terminated list
        FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI, FOF_WANTNUKEWARNING = 3, 0x4, 0x10, 0x40, 0x400, 0x4000
        op = self.OP(hwnd=None, wFunc=FO_DELETE, pFrom=ctypes.cast(buf, ctypes.c_void_p),
                     fFlags=FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING)
        rc = int(self.sh.SHFileOperationW(ctypes.byref(op)))
        return rc, bool(op.fAnyOperationsAborted)


# ================================================================================================ portable logic
def is_reparse(entry_or_path) -> bool:
    try:
        st = entry_or_path.stat(follow_symlinks=False) if hasattr(entry_or_path, "stat") and not isinstance(entry_or_path, Path) \
            else os.lstat(entry_or_path)
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def walk_files(root: Path, deadline: float):
    """Yield (path, size, mtime) for every regular file under root, skipping reparse points, until the deadline."""
    stack = [str(root)]
    while stack:
        if time.time() > deadline:
            return
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if is_reparse(e):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            yield e.path, st.st_size, st.st_mtime
                    except OSError:
                        continue
        except OSError:
            continue


def folder(path: str) -> Path:
    p = Path(_expand(str(path or "~"))).resolve()
    if not p.is_dir():
        raise NotADirectoryError(f"{p} isn't a folder")
    return p


def largest_files(path: str = "~", n: int = 15, seconds: float = 25.0) -> tuple[list[tuple[int, str]], bool]:
    root = folder(path)
    deadline = time.time() + seconds
    heap: list[tuple[int, str]] = []
    for p, size, _m in walk_files(root, deadline):
        if len(heap) < n:
            heapq.heappush(heap, (size, p))
        elif size > heap[0][0]:
            heapq.heapreplace(heap, (size, p))
    return sorted(heap, reverse=True), time.time() > deadline


def _hash(path: str, limit: int | None = None) -> str | None:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            left = limit
            while True:
                chunk = f.read(1 << 20 if left is None else min(1 << 20, left))
                if not chunk:
                    break
                h.update(chunk)
                if left is not None:
                    left -= len(chunk)
                    if left <= 0:
                        break
    except OSError:
        return None
    return h.hexdigest()


def duplicates(path: str = "~", min_bytes: int = 1 << 20, seconds: float = 40.0, max_groups: int = 20) -> tuple[list[dict], bool]:
    """Groups of files with identical content (same size, then same first 64 KB, then same full SHA-256). Read-only."""
    root = folder(path)
    deadline = time.time() + seconds
    by_size: dict[int, list[str]] = {}
    for p, size, _m in walk_files(root, deadline):
        if size >= min_bytes:
            by_size.setdefault(size, []).append(p)
    groups = []
    for size, ps in sorted(by_size.items(), reverse=True):
        if len(ps) < 2 or time.time() > deadline:
            continue
        by_head: dict[str, list[str]] = {}
        for p in ps:
            k = _hash(p, 65536)
            if k:
                by_head.setdefault(k, []).append(p)
        for same in by_head.values():
            if len(same) < 2:
                continue
            by_full: dict[str, list[str]] = {}
            for p in same:
                if time.time() > deadline:
                    break
                k = _hash(p)
                if k:
                    by_full.setdefault(k, []).append(p)
            for digest, dup in by_full.items():
                if len(dup) > 1:
                    groups.append({"size": size, "sha256": digest, "paths": sorted(dup), "wasted": size * (len(dup) - 1)})
    groups.sort(key=lambda g: -g["wasted"])
    return groups[:max_groups], time.time() > deadline


def check_recyclable(path: str, home: Path | None = None, protected: list[str] | None = None) -> tuple[Path, int]:
    """Canonical path + size if Pakman may offer to recycle it; ValueError with the reason otherwise."""
    from .platform import windows_protected
    home = (home or Path.home()).resolve()
    raw = Path(_expand(str(path or "").strip().strip('"')))
    if not str(raw).strip() or str(raw) == ".":
        raise ValueError("give the exact path of the file or folder")
    if not raw.is_absolute():
        raise ValueError(f"'{path}' isn't a full path; give the exact location (e.g. C:\\Users\\you\\Downloads\\old.zip)")
    if not os.path.lexists(raw):
        raise ValueError(f"'{raw}' doesn't exist")
    if is_reparse(raw):
        raise ValueError(f"'{raw}' is a link/junction; I won't recycle links (the target could be somewhere else)")
    real = raw.resolve()
    try:
        rel = real.relative_to(home)
    except ValueError:
        raise ValueError(f"'{real}' is outside your user folder; I only recycle your own files") from None
    if not rel.parts or (len(rel.parts) == 1 and rel.parts[0] in KNOWN_FOLDERS):
        raise ValueError(f"'{real}' is a whole personal folder; pick the files inside it instead")
    for prot in (protected if protected is not None else windows_protected()):
        try:
            real.relative_to(Path(prot).resolve())
            raise ValueError(f"'{real}' is in a protected location ({prot})")
        except ValueError as e:
            if "protected location" in str(e):
                raise
    if real.is_dir():
        size = sum(s for _p, s, _m in walk_files(real, time.time() + 10))
    else:
        size = real.stat().st_size
    return real, size


def split_paths(paths) -> list[str]:
    """'|' or newlines separate paths ('|' can't appear in a Windows file name; ',' and ';' can)."""
    if isinstance(paths, (list, tuple)):
        items = [str(p) for p in paths]
    else:
        items = str(paths or "").replace("\r", "").replace("\n", "|").split("|")
    return [p.strip().strip('"') for p in items if p.strip()]


def describe_targets(paths) -> str:
    """For the approval prompt: the exact items and sizes (or why one is refused)."""
    parts = []
    for p in split_paths(paths)[:MAX_RECYCLE]:
        try:
            real, size = check_recyclable(p)
            parts.append(f"{real} ({human_bytes(size)})")
        except (ValueError, OSError) as e:
            parts.append(f"{p} [refused: {e}]")
    return "move to the Recycle Bin: " + "; ".join(parts) if parts else "no paths given"


class Storage:
    def __init__(self, api=None, audit=None):
        self._api = api
        self.audit = audit

    @property
    def api(self):
        if self._api is None:
            self._api = Win()
        return self._api

    def drives_report(self) -> str:
        lines = []
        for d in self.api.drives():
            if not d["ready"]:
                lines.append(f"  {d['root']} ({d['type']}) - not ready (no disc/card, or disconnected)")
                continue
            pct = f"{(d['total'] - d['free']) * 100 // d['total']}% used, " if d.get("total") else ""
            free = f"{human_bytes(d['free'])} free of {human_bytes(d['total'])}" if d.get("total") else "size unknown"
            lines.append(f"  {d['root']} {d['label'] or '(no label)'} - {d['type']}, {d['filesystem']}, {pct}{free}")
        rb = self.api.recycle_bin()
        if rb is not None:
            lines.append(f"Recycle Bin: {rb['items']} item(s), {human_bytes(rb['bytes'])}.")
        return "Drives:\n" + "\n".join(lines) if lines else "Windows lists no drives."

    def recycle_bin_report(self) -> str:
        rb = self.api.recycle_bin()
        if rb is None:
            return "Windows didn't report the Recycle Bin size."
        return f"The Recycle Bin holds {rb['items']} item(s) using {human_bytes(rb['bytes'])}. (Emptying it deletes them for good; do that from the Recycle Bin itself.)"

    def proposal(self, home: Path | None = None, seconds: float = 25.0) -> str:
        """Candidates only. Nothing is deleted or moved."""
        from .. import paths as P
        home = home or Path.home()
        deadline = time.time() + seconds
        cands: list[tuple[int, str]] = []
        rb = None
        try:
            rb = self.api.recycle_bin()
        except Exception:  # noqa: BLE001
            pass
        if rb and rb["items"]:
            cands.append((rb["bytes"], f"Recycle Bin: {rb['items']} item(s) (empty it yourself from the Recycle Bin; that is permanent)"))
        tmp = Path(os.environ.get("TEMP") or os.environ.get("TMP") or (home / "AppData" / "Local" / "Temp"))
        if tmp.is_dir():
            cutoff = time.time() - 7 * 86400
            old = [(s, p) for p, s, m in walk_files(tmp, deadline) if m < cutoff]
            if old:
                cands.append((sum(s for s, _p in old), f"{len(old)} temporary file(s) older than 7 days in {tmp} (apps recreate what they need)"))
        dl = home / "Downloads"
        if dl.is_dir():
            cutoff = time.time() - 90 * 86400
            old = sorted(((s, p) for p, s, m in walk_files(dl, deadline) if m < cutoff), reverse=True)
            if old:
                biggest = "; ".join(f"{Path(p).name} ({human_bytes(s)})" for s, p in old[:5])
                cands.append((sum(s for s, _p in old), f"{len(old)} file(s) in Downloads untouched for 90+ days, biggest: {biggest}"))
        try:
            shots = P.sub("screens")
            sz = sum(s for _p, s, _m in walk_files(shots, deadline))
            if sz:
                cands.append((sz, f"Pakman's own screenshots in {shots}"))
        except Exception:  # noqa: BLE001
            pass
        from ..computer.diskusage import cleanup_places, dir_size
        for label, place in cleanup_places(home=home):
            if "Temp folder" in label or "screenshots" in label or time.time() >= deadline:
                continue                                    # already counted above
            try:
                if place.exists():
                    sz = dir_size(place, deadline)
                    if sz:
                        cands.append((sz, f"{label}: {place}"))
            except OSError:
                continue
        for sub in ("Videos", "Downloads", "Desktop", "Documents"):
            d = home / sub
            if d.is_dir() and time.time() < deadline:
                big = [(s, p) for p, s, _m in walk_files(d, deadline) if s >= 1 << 30]
                for s, p in sorted(big, reverse=True)[:3]:
                    cands.append((s, f"large file: {p}"))
        cands.sort(reverse=True)
        head = ""
        try:
            sys_drive = os.environ.get("SystemDrive", "C:") + "\\"
            du = shutil.disk_usage(sys_drive if os.name == "nt" else str(home))
            head = f"{sys_drive}: {human_bytes(du.used)} used of {human_bytes(du.total)} ({du.used * 100 // du.total}%), {human_bytes(du.free)} free.\n"
        except OSError:
            pass
        body = "\n".join(f"{human_bytes(s):>9}  {label}" for s, label in cands) or "nothing obvious to clean."
        tail = ("\nTo remove something, name the exact file(s) and I'll move them to the Recycle Bin after you approve. "
                "System files (Windows Update leftovers) need Windows' own Disk Cleanup.")
        return head + "Cleanup candidates (nothing has been deleted):\n" + body + tail + \
            ("\n(Scan stopped early; sizes are lower bounds.)" if time.time() > deadline else "")

    def recycle(self, paths) -> str:
        items = split_paths(paths)
        if not items:
            raise ValueError("give the exact file or folder path(s) to move to the Recycle Bin")
        if len(items) > MAX_RECYCLE:
            raise ValueError(f"at most {MAX_RECYCLE} items at a time")
        before = self.api.recycle_bin()
        done, failed = [], []
        for p in items:
            try:
                real, size = check_recyclable(p)
                root = real.anchor
                if self.api.drive_type(root) != "fixed" or self.api.recycle_bin(root) is None:
                    raise ValueError(f"{root} has no Recycle Bin I can use (not a local fixed drive), so I won't remove it")
                rc, aborted = self.api.to_recycle_bin(str(real))
                if aborted:
                    raise ValueError("cancelled (Windows asked about deleting it permanently and it was declined)")
                if rc != 0 or os.path.lexists(real):
                    raise ValueError(f"Windows couldn't move it (code {rc})")
                done.append((str(real), size))
            except (ValueError, OSError) as e:
                failed.append(f"{p}: {e}")
        after = self.api.recycle_bin()
        grew = before is None or after is None or after["items"] >= before["items"] + len(done) or not done
        if self.audit is not None:
            self.audit.log("storage_recycle", items=[p for p, _s in done], refused=len(failed), recycle_bin_grew=grew)
        out = []
        if done:
            out.append(f"Moved {len(done)} item(s), {human_bytes(sum(s for _p, s in done))}, to the Recycle Bin (checked: gone from their folder"
                       + (", and the Recycle Bin count went up" if before and after and grew else "") + "). Restore them from the Recycle Bin if needed:\n"
                       + "\n".join(f"  {p}" for p, _s in done))
            if not grew:
                out.append("Warning: the Recycle Bin count didn't go up as expected; check the Recycle Bin.")
        if failed:
            out.append("Not moved:\n" + "\n".join(f"  {f}" for f in failed))
        return "\n".join(out)

    def largest_report(self, path: str = "~", n: int = 15) -> str:
        rows, early = largest_files(path, n)
        if not rows:
            return f"No files found in {folder(path)}."
        return f"Largest files in {folder(path)}:\n" + "\n".join(f"{human_bytes(s):>9}  {p}" for s, p in rows) + \
            ("\n(stopped early - folder is huge)" if early else "")

    def duplicates_report(self, path: str = "~", min_mb: float = 1.0) -> str:
        groups, early = duplicates(path, int(float(min_mb) * (1 << 20)))
        if not groups:
            return f"No duplicate files of {min_mb:g} MB or more found in {folder(path)}." + (" (scan stopped early)" if early else "")
        lines = [f"Duplicate candidates in {folder(path)} (identical content by SHA-256; nothing was deleted):"]
        for g in groups:
            lines.append(f"  {len(g['paths'])} copies of {human_bytes(g['size'])} (could free {human_bytes(g['wasted'])}):")
            lines += [f"      {p}" for p in g["paths"]]
        if early:
            lines.append("(scan stopped early; there may be more)")
        return "\n".join(lines)
