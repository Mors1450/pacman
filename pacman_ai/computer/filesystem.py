"""Filesystem control. Safe by construction: overwritten files are backed up first and deletes go to a
trash folder instead of being unlinked, so almost everything Pakman does here can be undone."""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import stat
import time
from pathlib import Path

from .. import paths
from ..util import human_bytes
from ..winapp import cloudfiles


def resolve(path: str) -> Path:
    from ..paths import user_path                  # "~/Desktop" = the Desktop Windows really shows (it may be in OneDrive)
    return user_path(path).resolve()


SEARCH_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")


def find_named(name: str, depth: int = 3, limit: int = 20000) -> Path:
    """A file or folder the user named without a path ('hello.txt', 'Taxes 2026'): an existing path wins; otherwise it is
    looked for in the usual folders (Desktop, Documents, Downloads, Pictures, Music, Videos; 3 levels deep). Exactly one
    match is used; none or several raise with the places found - Pakman never guesses between two files."""
    from ..paths import known_folder
    p = resolve(name)
    if p.exists():
        return p
    raw = str(name or "").strip().strip('"')
    if not raw or any(c in raw for c in "/\\") or raw.startswith("~") or re.match(r"^[A-Za-z]:", raw):
        raise FileNotFoundError(f"{p} doesn't exist")
    want, hits, seen = raw.lower(), [], 0
    for f in SEARCH_FOLDERS:
        try:
            base = known_folder(f)
        except Exception:  # noqa: BLE001 - a known folder Windows doesn't have
            continue
        if not base.is_dir():
            continue
        stack = [(base, 0)]
        while stack and seen < limit:
            d, lvl = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                seen += 1
                if e.name.startswith((".", "~$")) or e.name.lower() in ("desktop.ini", "$recycle.bin", "node_modules"):
                    continue
                if e.name.lower() == want and Path(e.path) not in hits:
                    hits.append(Path(e.path))
                try:
                    if e.is_dir(follow_symlinks=False) and lvl + 1 < depth:
                        stack.append((Path(e.path), lvl + 1))
                except OSError:
                    pass
    if not hits:
        raise FileNotFoundError(f"I couldn't find '{raw}' in your {', '.join(SEARCH_FOLDERS[:-1])} or {SEARCH_FOLDERS[-1]} folders "
                                f"({depth} levels deep). Give me the folder it's in.")
    if len(hits) > 1:
        raise LookupError(f"There's more than one '{raw}': " + "; ".join(str(h) for h in hits[:6]) + ". Say which one (its folder).")
    return hits[0]


def dst_folder(dst: str) -> Path | None:
    """'documents', 'my desktop', 'the downloads folder', '~/Documents/School' or an existing folder -> that folder; else None."""
    from ..paths import known_folder
    t = re.sub(r"^(?:my |the )|\s+folder$", "", str(dst or "").strip().lower()).strip()
    if t in tuple(f.lower() for f in SEARCH_FOLDERS):
        return known_folder(t.capitalize())
    p = resolve(dst)
    return p if p.is_dir() else None


class FileSystem:
    def __init__(self, backups):
        self.backups = backups
        self.trash = paths.sub("trash")

    def read(self, path: str, start: int = 0, max_chars: int = 12000) -> str:
        note = ""
        try:
            p = find_named(path)
        except FileNotFoundError:
            # READING only: a model often guesses the folder ('D:\\a\\project\\notes.txt' for the file you named - measured with
            # qwen2.5:7b on CI). The exact file NAME found once in your usual folders is read, and the reply says where it was.
            name = re.split(r"[\\/]", str(path).strip().strip('"'))[-1]
            if not name or name == str(path).strip().strip('"'):
                raise
            try:
                p = find_named(name)
            except FileNotFoundError:
                raise FileNotFoundError(f"{path} doesn't exist") from None
            note = f"[{path} doesn't exist; this is {p}]\n"
        if p.is_dir():
            raise IsADirectoryError(f"{p} is a directory (use fs.list)")
        raw = p.read_bytes()[: 4 * 1024 * 1024]
        if b"\x00" in raw[:4096]:
            return f"{p} looks like a binary file ({human_bytes(p.stat().st_size)}); not displaying it."
        text = raw.decode("utf-8", errors="replace")
        start = max(0, int(start))
        chunk = text[start:start + int(max_chars)]
        more = len(text) - (start + len(chunk))
        return note + chunk + (f"\n...[{more} more chars; call again with start={start + len(chunk)}]" if more > 0 else "")

    def list(self, path: str = ".", depth: int = 1, max_entries: int = 200) -> str:
        root = resolve(path)
        if not root.is_dir():
            raise NotADirectoryError(str(root))
        lines, count = [], 0

        def walk(d: Path, level: int):
            nonlocal count
            try:
                entries = sorted(d.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
            except PermissionError:
                lines.append("  " * level + "[permission denied]")
                return
            for e in entries:
                if count >= max_entries:
                    return
                count += 1
                try:
                    st = e.lstat()
                    kind = "d" if stat.S_ISDIR(st.st_mode) else ("l" if stat.S_ISLNK(st.st_mode) else "-")
                    size = "" if kind == "d" else human_bytes(st.st_size)
                except OSError:
                    kind, size = "?", ""
                lines.append(f"{'  ' * level}{kind} {e.name}{'/' if kind == 'd' else ''}  {size}".rstrip())
                if kind == "d" and level + 1 < depth:
                    walk(e, level + 1)

        walk(root, 0)
        suffix = f"\n...[truncated at {max_entries} entries]" if count >= max_entries else ""
        return f"{root}\n" + "\n".join(lines) + suffix

    def write(self, path: str, content: str, overwrite: bool = True) -> str:
        p = resolve(path)
        existed = p.exists()
        if existed and not overwrite:
            raise FileExistsError(str(p))
        backup = self.backups.backup_file(p) if existed else None
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".pacman-tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, p)
        return f"wrote {len(content)} chars to {p}" + (f" (previous version backed up)" if backup else "")

    def append(self, path: str, content: str, line: bool = False) -> str:
        """Add text at the end. A bare name ('todo.txt') is the existing file of that name in your folders. line=True adds
        it as its own line (a line break first if the file doesn't end with one). Read back after."""
        p = resolve(path)
        if not p.exists():
            raw = str(path or "").strip().strip('"')
            if not any(c in raw for c in "/\\") and not raw.startswith("~"):
                p = find_named(raw)                      # an existing file by that name, or say none / which one
        if p.exists():
            self.backups.backup_file(p)
        text = content
        if line:
            ends = True
            if p.exists() and p.stat().st_size:
                with open(p, "rb") as f:
                    f.seek(-1, os.SEEK_END)
                    ends = f.read(1) in (b"\n", b"\r")
            text = ("" if ends else "\n") + content.rstrip("\r\n") + "\n"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(text)
        with open(p, encoding="utf-8", errors="replace") as f:
            tail = f.read()[-len(text) - 4:]
        if text.strip() and text.strip() not in tail:
            raise OSError(f"the text didn't land at the end of {p}")
        return f"appended {len(content)} chars to {p} (checked)"

    def mkdir(self, path: str, unique: bool = False) -> str:
        """Make a folder (and its parents). unique=True picks a free name ('New folder (2)') like Explorer does;
        otherwise an existing folder is reported as already there, not as created."""
        p = resolve(path)
        if unique:
            n, base = 2, p
            while p.exists():
                p, n = base.with_name(f"{base.name} ({n})"), n + 1
        elif p.is_dir():
            return f"{p} already exists - nothing to create"
        p.mkdir(parents=True, exist_ok=False)
        if not p.is_dir():
            raise OSError(f"the folder {p} didn't appear")
        return f"created {p} (checked)"

    def move(self, src: str, dst: str) -> str:
        s = find_named(src)
        d = dst_folder(dst)
        if d is not None:
            d = d / s.name
        else:
            d = resolve(dst)
        if d.exists() and d.is_file():
            self.backups.backup_file(d)
        shutil.move(str(s), str(d))
        if not d.exists() or s.exists():
            raise OSError(f"the move of {s.name} didn't take: check {d}")
        return f"moved {s} -> {d} (checked: it's there and gone from where it was)"

    def rename(self, src: str, new_name: str) -> str:
        """Give a file or folder a new name in the same folder; never overwrites, checked after."""
        s = find_named(src)
        new = str(new_name or "").strip().strip('"')
        if not new or any(c in new for c in '/\\:*?"<>|'):
            raise ValueError("the new name must be a plain name, without folders or any of / \\ : * ? \" < > |")
        if "." not in new and s.suffix and s.is_file():
            new += s.suffix                                             # 'rename notes.txt to ideas' keeps .txt
        d = s.with_name(new)
        if d.exists() and d.resolve() != s.resolve():
            raise FileExistsError(f"{d.name} already exists in {s.parent}; I didn't overwrite it")
        s.rename(d)
        if not d.exists():
            raise OSError(f"the rename didn't take: {d} isn't there")
        return f"renamed {s.name} -> {d.name} in {s.parent} (checked)"

    def copy(self, src: str, dst: str) -> str:
        s = find_named(src)
        folder = dst_folder(dst)
        d = folder / s.name if folder is not None else resolve(dst)
        if d.is_file():
            self.backups.backup_file(d)
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
        if s.is_file() and (not d.is_file() or d.stat().st_size != s.stat().st_size):
            raise OSError(f"the copy of {s.name} didn't come out right: check {d}")
        if s.is_dir() and not d.is_dir():
            raise OSError(f"the copy of {s.name} didn't take: check {d}")
        return f"copied {s} -> {d} (checked: it's there" + (" with the same size)" if s.is_file() else ")")

    def delete(self, path: str) -> str:
        p = resolve(path)
        if not p.exists() and not p.is_symlink():
            p = find_named(path)                         # 'delete hello.txt': the one file by that name in your folders, or ask
        if str(p) in ("/", str(Path.home())):
            raise PermissionError("refusing to delete / or your home directory")
        # One delete per slot: two same-named files deleted within the same second
        # must never collide or overwrite the earlier recoverable item.
        self.trash.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        slot = self.trash / stamp
        suffix = 2
        while True:
            try:
                slot.mkdir(exist_ok=False)
                break
            except FileExistsError:
                slot = self.trash / f"{stamp}-{suffix:04d}"
                suffix += 1
        dest = slot / p.name
        shutil.move(str(p), str(dest))
        (slot / (p.name + ".origin")).write_text(str(p), encoding="utf-8")
        return f"moved {p} to trash ({dest}); restore by moving it back"

    def info(self, path: str) -> str:
        p = resolve(path)
        st = p.stat()
        return (f"{p}\n type: {'directory' if p.is_dir() else 'file'}\n size: {human_bytes(st.st_size)}\n"
                f" mode: {stat.filemode(st.st_mode)}\n modified: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))}")

    def search(self, root: str = ".", name: str = "", text: str = "", limit: int = 40) -> str:
        base, hits, online = resolve(root), [], 0
        skip = {".git", "node_modules", "__pycache__", ".cache", ".venv"}
        for dirpath, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in skip]
            for f in files:
                if name and not fnmatch.fnmatch(f.lower(), name.lower() if "*" in name else f"*{name.lower()}*"):
                    continue
                fp = Path(dirpath) / f
                if text:
                    try:
                        st = fp.stat()
                        if st.st_size > 2_000_000:
                            continue
                        if cloudfiles.online_only(st):            # searching inside it would download it from OneDrive
                            online += 1
                            continue
                        for i, line in enumerate(fp.read_text(errors="ignore", encoding="utf-8").splitlines(), 1):
                            if text.lower() in line.lower():
                                hits.append(f"{fp}:{i}: {line.strip()[:120]}")
                                break
                    except OSError:
                        continue
                else:
                    hits.append(str(fp))
                if len(hits) >= limit:
                    return "\n".join(hits) + f"\n...[stopped at {limit} results]"
        note = (f"\n({online} online-only OneDrive file(s) not searched inside: that would download them)" if online else "")
        return ("\n".join(hits) or "no matches") + note
