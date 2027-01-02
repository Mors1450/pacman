"""PATH and environment diagnostics (blueprint 598), read-only, without exposing secrets.

Reads the user PATH (HKCU\\Environment) and the system PATH (HKLM ... Session Manager\\Environment) separately, as Windows
stores them. It reports folders that don't exist, duplicates, empty entries, %VARIABLES% that don't expand and the length limits.
It also says which copy of a command wins (for example the Microsoft Store 'python' stub in front of a real install).
Environment variable VALUES are never shown for names that look like secrets.
"""
from __future__ import annotations

import ntpath
import os
import re

SECRET_NAME = re.compile(r"(?i)(key|token|secret|passw(?:or)?d|pwd|credential|auth|cookie|session|private|signature|conn(?:ection)?_?str)")
SYSTEM_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
STORE_STUBS = re.compile(r"(?i)\\Microsoft\\WindowsApps\\?$")
PATHEXT_DEFAULT = ".COM;.EXE;.BAT;.CMD"


def registry_paths() -> dict[str, str]:
    """{'user': raw PATH, 'system': raw PATH} as stored (unexpanded)."""
    import winreg
    out = {}
    for label, hive, key in (("user", winreg.HKEY_CURRENT_USER, "Environment"), ("system", winreg.HKEY_LOCAL_MACHINE, SYSTEM_KEY)):
        try:
            with winreg.OpenKey(hive, key) as k:
                out[label] = str(winreg.QueryValueEx(k, "Path")[0] or "")
        except OSError:
            out[label] = ""
    return out


def _norm(p: str) -> str:
    return ntpath.normcase(ntpath.normpath(p.strip().strip('"'))).rstrip("\\/")


def analyse(raw: dict[str, str], expand=os.path.expandvars, isdir=os.path.isdir) -> list[tuple[str, str]]:
    """[(level, finding)] for the stored PATHs. Pure apart from `expand`/`isdir`."""
    found: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
    for scope in ("system", "user"):                          # Windows builds PATH as system first, then user
        value = raw.get(scope, "")
        if len(value) > 2047:
            found.append(("medium", f"the {scope} PATH is {len(value)} characters; some installers and the classic editor cut it at 2047"))
        for entry in value.split(";"):
            if not entry.strip():
                if value.strip():
                    found.append(("low", f"an empty entry in the {scope} PATH (a stray ';')"))
                continue
            full = expand(entry.strip().strip('"'))
            if "%" in full:
                found.append(("medium", f"{scope} PATH entry {entry.strip()} uses a variable that isn't set"))
                continue
            key = _norm(full)
            if key in seen:
                found.append(("low", f"{full} is in the PATH twice ({seen[key]} and {scope})"))
                continue
            seen[key] = scope
            if not isdir(full):
                found.append(("medium", f"{full} ({scope} PATH) doesn't exist - left over from an uninstall?"))
    total = sum(len(v) for v in raw.values())
    if total > 32000:
        found.append(("high", f"PATH is {total} characters together; Windows' limit is 32767 and programs may fail to start"))
    return found


def which_all(cmd: str, path: str | None = None, pathext: str | None = None, isfile=os.path.isfile) -> list[str]:
    """Every match for `cmd` in PATH order (what runs is the first)."""
    exts = [e.lower() for e in (pathext or os.environ.get("PATHEXT", PATHEXT_DEFAULT)).split(";") if e]
    names = [cmd] if ntpath.splitext(cmd)[1] else [cmd + e for e in exts]
    out, seen = [], set()
    for d in (path if path is not None else os.environ.get("PATH", "")).split(";"):
        d = d.strip().strip('"')
        if not d:
            continue
        for n in names:
            p = ntpath.join(d, n)
            k = ntpath.normcase(p)
            if k not in seen and isfile(p):
                seen.add(k)
                out.append(p)
    return out


def describe_which(cmd: str, **kw) -> str:
    hits = which_all(cmd, **kw)
    if not hits:
        return f"'{cmd}' isn't on your PATH."
    out = [f"'{cmd}' runs {hits[0]}"]
    if STORE_STUBS.search(ntpath.dirname(hits[0])):
        out.append("  That is the Microsoft Store shortcut, not an installed program"
                   + (f" - a real one is further down ({hits[1]}). Turn off its App execution alias in Settings > Apps > Advanced app settings."
                      if len(hits) > 1 else "."))
    if len(hits) > 1:
        out.append("  Also on PATH (not used while the first one is there): " + "; ".join(hits[1:5]))
    return "\n".join(out)


def environment(env: dict | None = None) -> list[str]:
    """Variable names with values; secret-looking names show only that they are set."""
    env = dict(os.environ if env is None else env)
    out = []
    for name in sorted(env, key=str.lower):
        if name.upper() == "PATH":
            continue
        value = str(env[name])
        out.append(f"{name} = (set, hidden)" if SECRET_NAME.search(name) else f"{name} = {value[:160]}")
    return out


def report(raw: dict[str, str] | None = None, commands=("python", "py", "git", "node", "npm", "code")) -> str:
    raw = registry_paths() if raw is None else raw
    findings = analyse(raw)
    n = sum(len([e for e in v.split(";") if e.strip()]) for v in raw.values())
    out = [f"PATH: {n} entries ({len([e for e in raw.get('system', '').split(';') if e.strip()])} system, "
           f"{len([e for e in raw.get('user', '').split(';') if e.strip()])} user)."]
    out += [f"[{lv}] {txt}" for lv, txt in findings] or ["No PATH problems found."]
    # what a NEW terminal gets (system PATH then user PATH, expanded), not Pakman's own possibly older copy
    fresh = ";".join(os.path.expandvars(raw.get(s, "")) for s in ("system", "user"))
    out.append("Which program runs in a new terminal:")
    out += ["  " + describe_which(c, path=fresh).replace("\n", "\n  ") for c in commands if which_all(c, path=fresh)]
    out.append("(Read-only. Changes to PATH go through Settings > System > About > Advanced system settings > Environment Variables;"
               " programs already running keep the old PATH until restarted.)")
    return "\n".join(out)
