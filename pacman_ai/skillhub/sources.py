"""Where a skill comes from, fetched into a staging folder for review. Nothing here installs or runs anything.

Accepted sources (everything remote must be pinned to an exact 40-character commit, so what you reviewed is what you get):
  C:\\path\\to\\skill-folder            a local folder (skill.json and/or SKILL.md)
  C:\\path\\to\\SKILL.md                one SKILL.md file on its own
  C:\\path\\to\\skill.zip               a zip archive (checked for path tricks, links and size bombs)
  github:owner/repo@<commit>[/subdir]  a GitHub repository at an exact commit (downloaded as an archive over HTTPS)
  https://github.com/owner/repo/tree/<commit>/subdir   the same, as a link
  git+https://host/repo.git@<commit>[#subdir]          any HTTPS git server, fetched with Git for Windows at that commit
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from ..compat import CREATE_NO_WINDOW, IS_WIN
from .manifest import MAX_FILES, MAX_TOTAL_BYTES, ManifestError

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
GH_PART = r"[A-Za-z0-9_.-]{1,100}"
MAX_ARCHIVE = 25 * 1024 * 1024            # download cap for a repository archive
MAX_RATIO = 200                           # a member that expands more than this is treated as a zip bomb
ALLOW_FILE_GIT = False                    # TESTS ONLY: lets a unit test fetch from a local git repository


class SourceError(ValueError):
    pass


def parse(src: str) -> dict:
    s = (src or "").strip().strip('"')
    if not s:
        raise SourceError("say where the skill is: a folder, a .zip, a SKILL.md, or github:owner/repo@<commit>")
    m = re.match(rf"^github:({GH_PART})/({GH_PART})@([0-9a-fA-F]+)(?:/(.+))?$", s)
    if m:
        return _github(m.group(1), m.group(2), m.group(3), m.group(4) or "")
    if s.lower().startswith("https://github.com/"):
        u = urllib.parse.urlparse(s)
        m = re.match(rf"^/({GH_PART})/({GH_PART})/(?:tree|blob)/([^/]+)(?:/(.*))?$", u.path)
        if not m:
            raise SourceError("use a link to a folder at an exact commit: https://github.com/<owner>/<repo>/tree/<40-char commit>/<folder>")
        sub = (m.group(4) or "").strip("/")
        if sub.lower().endswith(("skill.md", "skill.json")):
            sub = str(PurePosixPath(sub).parent).strip(".")
        return _github(m.group(1), m.group(2), m.group(3), sub)
    if s.lower().startswith("git+"):
        m = re.match(r"^git\+(.+?)@([0-9a-fA-F]+)(?:#(.+))?$", s)
        if not m:
            raise SourceError("a git source must end with @<40-char commit>, e.g. git+https://host/repo.git@<commit>#folder")
        url = m.group(1)
        scheme = urllib.parse.urlparse(url).scheme
        if scheme != "https" and not (ALLOW_FILE_GIT and scheme == "file"):
            raise SourceError("only https:// git servers are allowed")
        return {"kind": "git", "url": url, "commit": _sha(m.group(2)), "subdir": _subdir(m.group(3) or ""), "source": s}
    if re.match(r"^[a-z][a-z0-9+.-]*://", s, re.I):
        raise SourceError("remote skills must come from GitHub or a git server pinned to a commit (see the help for the formats)")
    p = Path(os.path.expandvars(os.path.expanduser(s)))
    if p.is_dir():
        return {"kind": "folder", "path": str(p.resolve()), "source": str(p.resolve())}
    if p.is_file() and p.suffix.lower() == ".zip":
        return {"kind": "zip", "path": str(p.resolve()), "source": str(p.resolve())}
    if p.is_file() and p.name.lower() in ("skill.md", "skill.json"):
        return {"kind": "file", "path": str(p.resolve()), "source": str(p.resolve())}
    raise SourceError(f"can't find a skill at '{s[:120]}'")


def _sha(c: str) -> str:
    c = c.lower()
    if not SHA_RE.match(c):
        raise SourceError("pin the exact commit (the full 40-character hash), not a branch or tag: branches can change after you review them")
    return c


def _subdir(sub: str) -> str:
    sub = sub.strip().strip("/")
    parts = PurePosixPath(sub).parts if sub else ()
    if any(p in ("..", ".") or ":" in p or "\\" in p for p in parts):
        raise SourceError("the folder inside the repository can't contain '..', ':' or backslashes")
    return "/".join(parts)


def _github(owner, repo, ref, sub) -> dict:
    commit = _sha(ref)
    sub = _subdir(sub)
    return {"kind": "github", "owner": owner, "repo": repo, "commit": commit, "subdir": sub,
            "url": f"https://codeload.github.com/{owner}/{repo}/zip/{commit}",
            "source": f"github:{owner}/{repo}@{commit}" + (f"/{sub}" if sub else "")}


# ---------------------------------------------------------------- staging

def stage(src: str, dest: Path, opener=None, git_exe: str | None = None) -> dict:
    """Fetch the source into `dest` (which must not exist yet). Returns provenance. Raises SourceError/ManifestError."""
    info = parse(src)
    dest = Path(dest)
    if dest.exists():
        raise SourceError("staging folder already exists")
    kind = info["kind"]
    if kind == "folder":
        _copy_tree(Path(info["path"]), dest)
    elif kind == "file":
        dest.mkdir(parents=True)
        p = Path(info["path"])
        if p.stat().st_size > 2 * 1024 * 1024:
            raise SourceError("that file is too big for a skill")
        shutil.copyfile(p, dest / ("SKILL.md" if p.name.lower() == "skill.md" else "skill.json"))
    elif kind == "zip":
        with open(info["path"], "rb") as f:
            data = f.read(MAX_ARCHIVE + 1)
        if len(data) > MAX_ARCHIVE:
            raise SourceError("that zip is too big")
        _extract_zip(data, dest, "")
    elif kind == "github":
        op = opener or _https_open
        with op(info["url"]) as r:
            data = r.read(MAX_ARCHIVE + 1)
        if len(data) > MAX_ARCHIVE:
            raise SourceError("that repository archive is too big (25 MB limit)")
        _extract_zip(data, dest, info["subdir"], strip_top=True)
    elif kind == "git":
        _git_fetch(info, dest, git_exe)
    prov = {k: v for k, v in info.items() if k in ("kind", "source", "commit", "url", "subdir", "owner", "repo")}
    prov["fetched"] = time.time()
    return prov


def _https_open(url: str):
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in ("codeload.github.com",):
        raise SourceError("refusing to download from an unexpected host")
    req = urllib.request.Request(url, headers={"User-Agent": "Pakman-skills"})
    return urllib.request.urlopen(req, timeout=60)


def _copy_tree(src: Path, dest: Path) -> None:
    """Copy without following links; the manifest checks then run on the copy."""
    from .manifest import list_files
    files = list_files(src)                               # rejects links, junctions and oversized trees before copying
    dest.mkdir(parents=True)
    for rel, p in files:
        t = dest / Path(*PurePosixPath(rel).parts)
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, t)


def _safe_member(name: str) -> PurePosixPath | None:
    n = name.replace("\\", "/")
    if n.endswith("/"):
        return None
    pp = PurePosixPath(n)
    if pp.is_absolute() or any(part in ("..", "") for part in pp.parts) or re.match(r"^[A-Za-z]:", n) or ":" in n:
        raise ManifestError(f"the archive contains an unsafe path: {name[:120]}")
    return pp


def _extract_zip(data: bytes, dest: Path, subdir: str, strip_top: bool = False) -> None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise SourceError("that is not a valid zip archive") from None
    members = zf.infolist()
    top = ""
    if strip_top:
        tops = {m.filename.replace("\\", "/").split("/", 1)[0] for m in members}
        if len(tops) != 1:
            raise SourceError("unexpected archive layout")
        top = tops.pop() + "/"
    prefix = top + (subdir + "/" if subdir else "")
    chosen, total = [], 0
    for m in members:
        name = m.filename.replace("\\", "/")
        if not name.startswith(prefix):
            continue
        if ((m.external_attr >> 16) & 0o170000) == 0o120000:
            raise ManifestError(f"the archive contains a link ({name[:80]}) - not allowed")
        rel = _safe_member(name[len(prefix):]) if name[len(prefix):] else None
        if rel is None:
            continue
        if m.compress_size and m.file_size / max(m.compress_size, 1) > MAX_RATIO and m.file_size > 1_000_000:
            raise ManifestError(f"'{rel}' expands suspiciously (possible zip bomb)")
        total += m.file_size
        chosen.append((m, rel))
        if len(chosen) > MAX_FILES or total > MAX_TOTAL_BYTES:
            raise ManifestError("the skill is too big (at most 200 files and 8 MB)")
    if not chosen:
        raise SourceError(f"no files found{' in folder ' + subdir if subdir else ''} in that archive")
    dest.mkdir(parents=True)
    root = dest.resolve()
    for m, rel in chosen:
        t = (dest / Path(*rel.parts)).resolve()
        if not str(t).startswith(str(root) + os.sep):
            raise ManifestError(f"the archive tries to write outside its folder: {rel}")
        t.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(m) as fsrc, open(t, "wb") as fdst:
            got = fsrc.read(m.file_size + 1)
            if len(got) > m.file_size:
                raise ManifestError(f"'{rel}' is bigger than the archive says")
            fdst.write(got)


def _git_fetch(info: dict, dest: Path, git_exe: str | None) -> None:
    git = git_exe or shutil.which("git")
    if not git:
        raise SourceError("Git for Windows isn't installed. Install it (winget install Git.Git) or use a github: source instead")
    work = Path(tempfile.mkdtemp(prefix="pmgit"))
    hooks = work / "nohooks"
    hooks.mkdir()
    repo = work / "repo"
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "PATHEXT", "COMSPEC", "WINDIR", "TEMP", "TMP",
                                                                 "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_ASKPASS": "", "GCM_INTERACTIVE": "never"})
    allow = "always" if ALLOW_FILE_GIT else "never"
    base = [git, "-c", f"core.hooksPath={hooks}", "-c", "core.symlinks=false", "-c", "protocol.allow=never",
            "-c", "protocol.https.allow=always", "-c", f"protocol.file.allow={allow}", "-c", "submodule.recurse=false",
            "-c", "core.fsmonitor=false"]
    flags = {"creationflags": CREATE_NO_WINDOW} if IS_WIN else {}

    def run(args, cwd):
        r = subprocess.run(base + args, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=180,
                           stdin=subprocess.DEVNULL, **flags)
        if r.returncode:
            raise SourceError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[-300:]}")
        return r.stdout.strip()
    try:
        repo.mkdir()
        run(["init", "-q"], repo)
        run(["fetch", "-q", "--depth", "1", "--no-tags", "--", info["url"], info["commit"]], repo)
        run(["checkout", "-q", "--detach", "FETCH_HEAD"], repo)
        head = run(["rev-parse", "HEAD"], repo)
        if head.lower() != info["commit"]:
            raise SourceError(f"the server returned commit {head[:12]}, not the pinned {info['commit'][:12]}")
        src = repo / Path(*PurePosixPath(info["subdir"]).parts) if info["subdir"] else repo
        if not src.is_dir():
            raise SourceError(f"folder '{info['subdir']}' is not in that commit")
        rmtree(repo / ".git")
        _copy_tree(src, dest)
    finally:
        rmtree(work)


def rmtree(path: Path) -> None:
    """Delete a folder, including read-only files (git marks its object files read-only on Windows)."""
    import stat as _stat
    import sys

    def fix(func, p, *_):
        try:
            os.chmod(p, _stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    if not Path(path).exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=fix)
    else:
        shutil.rmtree(path, onerror=fix)
