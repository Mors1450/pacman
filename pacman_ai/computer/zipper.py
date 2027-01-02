"""Zip a folder or file into a NEW .zip next to it ("zip my documents folder"). Never overwrites: an existing name gets (2), (3)...
Refuses very large inputs up front (it would tie the PC up for minutes) instead of half-writing an archive."""
from __future__ import annotations

import os
import zipfile
from pathlib import Path
from ..paths import expand as _expand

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
    return make_zip(path)[1]


def make_zip(path: str):
    from ..paths import user_path                 # "~/Desktop/x" = the Desktop Windows really shows (it may be in OneDrive)
    p = user_path(str(path)).resolve()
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
    return Path(out), f"Zipped {len(files)} file(s) ({total / 1024 ** 2:.1f} MB) into {out} - checked: it opens and lists all {n}."


MAX_UNZIP_BYTES = 4 * 1024 ** 3
MAX_RATIO = 200                         # a member that inflates more than 200x is a zip bomb


def _free_folder(p: Path) -> Path:
    out = p.with_suffix("")
    n = 2
    while out.exists():
        out = p.with_name(f"{p.stem} ({n})")
        n += 1
    return out


def unzip_path(path: str) -> str:
    """Extract a .zip into a NEW folder next to it (never over anything). Refuses entries that would land outside that
    folder (zip-slip: '..', absolute paths, drive letters), links, encrypted entries, and zip bombs (over 4 GB in total,
    over 20,000 files, or a member that inflates more than 200x). Verified: every file is there with its size."""
    p = Path(_expand(path)).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"There's no file at {p}.")
    if p.suffix.lower() != ".zip":
        raise ValueError(f"{p.name} isn't a .zip file")
    try:
        z = zipfile.ZipFile(p)
    except zipfile.BadZipFile:
        raise ValueError(f"{p.name} isn't a valid zip (it may be damaged or another format)") from None
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES:
            raise ValueError(f"{p.name} holds more than {MAX_FILES:,} files - too many to unzip here.")
        total = sum(i.file_size for i in infos)
        if total > MAX_UNZIP_BYTES:
            raise ValueError(f"{p.name} would unpack to {total / 1024 ** 3:.1f} GB - over the 4 GB limit here.")
        for i in infos:
            name = i.filename.replace("\\", "/")
            parts = [x for x in name.split("/") if x not in ("", ".")]
            if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
                raise ValueError(f"{p.name} contains '{i.filename}', which would land outside the folder - I won't unzip it.")
            if (i.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"{p.name} contains a link ('{i.filename}') - I won't unzip it.")
            if i.flag_bits & 0x1:
                raise ValueError(f"{p.name} is password-protected - open it in File Explorer and type the password there.")
            if i.compress_size and i.file_size / i.compress_size > MAX_RATIO and i.file_size > 10 * 1024 ** 2:
                raise ValueError(f"'{i.filename}' inflates {i.file_size // max(1, i.compress_size)}x - that looks like a zip bomb.")
        out = _free_folder(p)
        tmp = out.with_name(out.name + ".part")
        try:
            tmp.mkdir()
            for i in infos:
                dest = (tmp / i.filename.replace("\\", "/")).resolve()
                if tmp.resolve() not in dest.parents:
                    raise ValueError(f"'{i.filename}' would land outside the folder")
                dest.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with z.open(i) as src, open(dest, "wb") as dst:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > i.file_size + 1024:                  # the header lied about the size
                            raise ValueError(f"'{i.filename}' is bigger than the zip says - stopped")
                        dst.write(chunk)
            os.replace(tmp, out)
        except BaseException:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        missing = [i.filename for i in infos if not (out / i.filename).is_file() or (out / i.filename).stat().st_size != i.file_size]
    if missing:
        raise OSError(f"Unzipped into {out}, but {len(missing)} file(s) didn't come out right: {', '.join(missing[:5])}")
    return f"Unzipped {len(infos)} file(s) ({total / 1024 ** 2:.1f} MB) into {out} - checked: every file is there with its size."
