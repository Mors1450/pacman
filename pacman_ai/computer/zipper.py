"""Zip a folder or file into a NEW .zip next to it ("zip my documents folder"). Never overwrites: an existing name gets (2), (3)...
Refuses very large inputs up front (it would tie the PC up for minutes) instead of half-writing an archive."""
from __future__ import annotations

import os
import zipfile
from pathlib import Path

MAX_BYTES = 2 * 1024 ** 3
MAX_FILES = 20_000


def _free_name(p: Path) -> Path:
    out = p.with_name(p.name + ".zip") if p.is_dir() else p.with_suffix(p.suffix + ".zip")
    n = 2
    while out.exists():
        out = out.with_name(f"{p.name} ({n}).zip")
        n += 1
    return out


def zip_path(path: str) -> str:
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"There's nothing at {p}.")
    files = []
    if p.is_file():
        files = [p]
    else:
        for root, dirs, names in os.walk(p, followlinks=False):
            dirs[:] = [d for d in dirs if not Path(root, d).is_symlink()]       # never follow links/junctions out of the folder
            files += [Path(root, n) for n in names if not Path(root, n).is_symlink()]
            if len(files) > MAX_FILES:
                raise ValueError(f"{p.name} has more than {MAX_FILES:,} files - too big to zip here. Pick a smaller folder.")
    total = sum(f.stat().st_size for f in files)
    if total > MAX_BYTES:
        raise ValueError(f"{p.name} is {total / 1024 ** 3:.1f} GB - over the 2 GB limit for zipping here. Pick a smaller folder.")
    out = _free_name(p)
    tmp = out.with_name(out.name + ".part")
    base = p.parent
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.write(f, f.relative_to(base))
        os.replace(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    with zipfile.ZipFile(out) as z:                                             # verify: the archive opens and lists every file
        n = len(z.namelist())
    if n != len(files):
        raise OSError(f"The zip has {n} files but {len(files)} were expected.")
    return f"Zipped {len(files)} file(s) ({total / 1024 ** 2:.1f} MB) into {out} - checked: it opens and lists all {n}."
