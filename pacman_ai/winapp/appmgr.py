"""Application and game manager: what is installed, finding software from legitimate sources, installing, progress,
uninstalling and verifying the result.

Sources:
- Installed programs: the Windows "Installed apps" registry (Uninstall keys: machine 64/32-bit and per-user).
- Steam games: Steam's own library files (libraryfolders.vdf, appmanifest_*.acf).
- Epic games: the Epic launcher's manifests.
- Finding software: the Steam store's public search/details API (games) and winget (Microsoft's package manager, which only
  uses the official winget source here).

Rules:
- Installing and uninstalling always ask the user (Guardian risk 3).
  - The approval names the exact package, source, id, size and free space.
  - It is bound to those exact arguments, so a different target needs a new approval.
- Steam installs and uninstalls go through Steam itself (steam://install/<appid>, steam://uninstall/<appid>). Steam shows its
  own window and handles licences and accounts; Pakman never buys anything or touches anti-cheat or DRM.
- winget installs use the official `winget` source and exact package ids. The approval says that installing accepts the
  package's licence.
- Uninstalling a registry app prefers `winget uninstall --product-code <key>`, then the app's own QuietUninstallString or
  UninstallString. MSI install switches are turned into remove switches (msiexec /X).
- Results are verified from an independent read: the manifest or registry entry appears or disappears. "Started" is never
  reported as "done".

`reg`, `runner`, `opener` and folder roots are injectable. Unit tests pass labelled fakes; CI-Windows uses the real ones."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..compat import CREATE_NO_WINDOW

UNINSTALL_KEYS = (("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                  ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                  ("HKCU", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"))

# What people call things -> what the store / installed list calls them.
ALIASES = {
    "cs2": "counter-strike 2", "cs 2": "counter-strike 2", "counter strike 2": "counter-strike 2", "csgo": "counter-strike 2",
    "cs go": "counter-strike 2", "counter strike": "counter-strike 2", "gta 5": "grand theft auto v", "gta v": "grand theft auto v",
    "gta5": "grand theft auto v", "rdr2": "red dead redemption 2", "lol": "league of legends", "dota": "dota 2",
    "tf2": "team fortress 2", "pubg": "pubg: battlegrounds", "r6": "tom clancy's rainbow six siege", "apex": "apex legends",
    "cod": "call of duty", "warzone": "call of duty", "vs code": "visual studio code", "vscode": "visual studio code",
    "code": "visual studio code", "chrome": "google chrome", "firefox": "mozilla firefox", "discord": "discord",
    "spotify": "spotify", "steam": "steam", "obs": "obs studio", "7zip": "7-zip", "7 zip": "7-zip", "vlc": "vlc media player",
    "node": "node.js", "nodejs": "node.js", "python": "python", "git": "git",
}
# winget ids for common apps (exact ids from the official winget source).
WINGET_IDS = {
    "google chrome": "Google.Chrome", "mozilla firefox": "Mozilla.Firefox", "discord": "Discord.Discord",
    "spotify": "Spotify.Spotify", "steam": "Valve.Steam", "visual studio code": "Microsoft.VisualStudioCode",
    "obs studio": "OBSProject.OBSStudio", "7-zip": "7zip.7zip", "vlc media player": "VideoLAN.VLC", "node.js": "OpenJS.NodeJS.LTS",
    "git": "Git.Git", "epic games launcher": "EpicGames.EpicGamesLauncher", "notepad++": "Notepad++.Notepad++",
    "python": "Python.Python.3.12", "zoom": "Zoom.Zoom", "brave": "Brave.Brave", "telegram": "Telegram.TelegramDesktop",
    "whatsapp": "9NKSQGP7F2NH", "blender": "BlenderFoundation.Blender", "gimp": "GIMP.GIMP", "audacity": "Audacity.Audacity",
}
GAME_WORDS = re.compile(r"\b(game|games|steam)\b", re.I)


@dataclass
class App:
    name: str
    source: str                       # registry | steam | epic
    id: str = ""                      # registry key name | steam appid | epic AppName
    version: str = ""
    publisher: str = ""
    location: str = ""
    size_bytes: int = 0
    uninstall: str = ""
    quiet_uninstall: str = ""
    hive: str = ""
    state: str = "installed"          # installed | downloading 42% | update required | ...
    extra: dict = field(default_factory=dict)

    def label(self) -> str:
        bits = [self.source if self.source != "registry" else "Windows"]
        if self.version:
            bits.append(f"v{self.version}")
        if self.size_bytes:
            bits.append(human(self.size_bytes))
        if self.state != "installed":
            bits.append(self.state)
        return f"{self.name} ({', '.join(bits)})"


def human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def norm(text: str) -> str:
    t = re.sub(r"[™®©]", "", str(text or "").lower())
    t = re.sub(r"[^a-z0-9:+.\- ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return ALIASES.get(t, t)


# ------------------------------------------------------------------------------------------------ installed: registry
def registry_apps(reg=None) -> list[App]:
    """Programs from the Windows 'Installed apps' registry. Hidden components and update packages are skipped."""
    if reg is None:
        if os.name != "nt":
            return []
        import winreg as reg
    hives = {"HKLM": reg.HKEY_LOCAL_MACHINE, "HKCU": reg.HKEY_CURRENT_USER}
    out: dict[tuple, App] = {}
    for hive_name, path in UNINSTALL_KEYS:
        try:
            root = reg.OpenKey(hives[hive_name], path)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    sub = reg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with reg.OpenKey(root, sub) as k:
                        v = _values(reg, k)
                except OSError:
                    continue
                name = str(v.get("DisplayName") or "").strip()
                if not name or int(v.get("SystemComponent") or 0) == 1 or v.get("ParentKeyName") or v.get("ReleaseType") in ("Update", "Hotfix", "Security Update"):
                    continue
                a = App(name=name, source="registry", id=sub, version=str(v.get("DisplayVersion") or ""), publisher=str(v.get("Publisher") or ""),
                        location=str(v.get("InstallLocation") or ""), size_bytes=int(v.get("EstimatedSize") or 0) * 1024,
                        uninstall=str(v.get("UninstallString") or ""), quiet_uninstall=str(v.get("QuietUninstallString") or ""), hive=hive_name)
                out.setdefault((norm(name), a.version), a)
    return sorted(out.values(), key=lambda a: a.name.lower())


def _values(reg, key) -> dict:
    vals, i = {}, 0
    while True:
        try:
            n, d, _t = reg.EnumValue(key, i)
        except OSError:
            return vals
        vals[n] = d
        i += 1


# ------------------------------------------------------------------------------------------------ installed: Steam / Epic
def parse_vdf(text: str) -> dict:
    """Valve KeyValues text ("key" "value" / "key" { ... }) -> nested dict. Keys are lower-cased."""
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text or "")
    stack: list[dict] = [{}]
    key = None
    for quoted, brace in tokens:
        if brace == "{":
            new: dict = {}
            stack[-1][(key or "").lower()] = new
            stack.append(new)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = quoted.replace("\\\\", "\\")
        else:
            stack[-1][key.lower()] = quoted.replace("\\\\", "\\")
            key = None
    return stack[0]


def steam_root(reg=None) -> Path | None:
    if reg is None:
        if os.name != "nt":
            return None
        import winreg as reg
    for hive, path, value in ((reg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                              (reg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                              (reg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath")):
        try:
            with reg.OpenKey(hive, path) as k:
                p = Path(str(reg.QueryValueEx(k, value)[0]))
                if (p / "steam.exe").exists() or (p / "steamapps").exists():
                    return p
        except OSError:
            continue
    return None


def steam_libraries(root: Path | None) -> list[Path]:
    if not root:
        return []
    libs = [root]
    f = root / "steamapps" / "libraryfolders.vdf"
    if f.exists():
        data = parse_vdf(f.read_text(encoding="utf-8", errors="replace")).get("libraryfolders", {})
        for v in data.values():
            p = v.get("path") if isinstance(v, dict) else None
            if p and Path(p) not in libs:
                libs.append(Path(p))
    return [p for p in libs if (p / "steamapps").exists()]


STEAM_STATE = {4: "installed", 6: "update required", 1026: "downloading", 1030: "downloading", 1042: "downloading", 1044: "updating"}


def steam_games(root: Path | None = None, reg=None) -> list[App]:
    root = root if root is not None else steam_root(reg)
    out = []
    for lib in steam_libraries(root):
        for f in sorted((lib / "steamapps").glob("appmanifest_*.acf")):
            st = parse_vdf(f.read_text(encoding="utf-8", errors="replace")).get("appstate", {})
            name, appid = st.get("name", ""), st.get("appid", "")
            if not name or not appid or appid == "228980":          # 228980 = Steamworks Common Redistributables
                continue
            flags = int(st.get("stateflags") or 0)
            state = "installed" if flags == 4 else STEAM_STATE.get(flags, f"steam state {flags}")
            done, total = int(st.get("bytesdownloaded") or 0), int(st.get("bytestodownload") or 0)
            if flags != 4 and total:
                state = f"downloading {int(100 * done / total)}% ({human(done)} of {human(total)})"
            out.append(App(name=name, source="steam", id=appid, location=str(lib / "steamapps" / "common" / st.get("installdir", "")),
                           size_bytes=int(st.get("sizeondisk") or 0), state=state,
                           uninstall=f"steam://uninstall/{appid}", extra={"library": str(lib), "flags": flags, "done": done, "total": total}))
    return out


def epic_games(manifests: Path | None = None) -> list[App]:
    d = manifests or Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    out = []
    for f in sorted(d.glob("*.item")) if d.exists() else []:
        try:
            m = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            continue
        if not m.get("DisplayName") or m.get("bIsIncompleteInstall") is None and not m.get("InstallLocation"):
            continue
        out.append(App(name=m["DisplayName"], source="epic", id=str(m.get("AppName", "")), version=str(m.get("AppVersionString", "")),
                       location=str(m.get("InstallLocation", "")), size_bytes=int(m.get("InstallSize") or 0),
                       state="incomplete install" if m.get("bIsIncompleteInstall") else "installed"))
    return out


def inventory(reg=None, steam: Path | None = None, epic: Path | None = None) -> list[App]:
    """Everything installed: games from Steam/Epic first (they also appear in the registry - those duplicates are dropped)."""
    games = steam_games(steam, reg) + epic_games(epic)
    seen = {norm(g.name) for g in games}
    return games + [a for a in registry_apps(reg) if norm(a.name) not in seen]


def match_installed(query: str, apps: list[App]) -> list[App]:
    """Best matches for what the user called it, strongest first. Exact (or alias) name beats a word match. Never fuzzy guessing."""
    q = norm(query)
    if not q:
        return []
    exact = [a for a in apps if norm(a.name) == q]
    if exact:
        return exact
    words = q.split()
    starts = [a for a in apps if norm(a.name).startswith(q + " ") or norm(a.name).startswith(q + ":")]
    if starts:
        return starts
    return [a for a in apps if all(re.search(r"\b" + re.escape(w) + r"\b", norm(a.name)) for w in words)]


# ------------------------------------------------------------------------------------------------ finding software
def _get_json(url: str, opener=None, timeout: float = 12):
    req = urllib.request.Request(url, headers={"User-Agent": "Pakman/1 (Windows desktop assistant)"})
    with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
        return json.loads(r.read(2_000_000).decode("utf-8", "replace"))


def steam_search(term: str, opener=None, cc: str = "US") -> list[dict]:
    """The Steam store's public search API. Returns [{appid, name, price, free}] in Steam's order."""
    url = "https://store.steampowered.com/api/storesearch/?" + urllib.parse.urlencode({"term": norm(term) or term, "l": "english", "cc": cc})
    items = (_get_json(url, opener) or {}).get("items") or []
    out = []
    for it in items[:10]:
        price = it.get("price") or {}
        out.append({"appid": str(it.get("id")), "name": str(it.get("name", "")), "free": not price,
                    "price": (f"{price.get('final', 0) / 100:.2f} {price.get('currency', '')}".strip() if price else "free")})
    return out


def storage_from_requirements(html: str) -> int:
    """'Storage: 85 GB available space' in Steam's requirement text -> bytes (0 when not stated)."""
    m = re.search(r"(?:Storage|Hard (?:Disk|Drive)(?: Space)?)\s*:?\s*(?:</strong>)?\s*([\d.,]+)\s*(GB|MB|TB)", html or "", re.I)
    if not m:
        return 0
    n = float(m.group(1).replace(",", ""))
    return int(n * {"MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}[m.group(2).upper()])


def steam_details(appid: str, opener=None, cc: str = "US") -> dict:
    url = "https://store.steampowered.com/api/appdetails?" + urllib.parse.urlencode({"appids": appid, "cc": cc, "l": "english"})
    d = ((_get_json(url, opener) or {}).get(str(appid)) or {})
    if not d.get("success"):
        return {}
    data = d.get("data") or {}
    req = data.get("pc_requirements") or {}
    req = req if isinstance(req, dict) else {}
    minimum = req.get("minimum", "")
    text = re.sub(r"<[^>]+>", " ", minimum)
    return {"appid": str(appid), "name": data.get("name", ""), "free": bool(data.get("is_free")),
            "price": (data.get("price_overview") or {}).get("final_formatted", "free" if data.get("is_free") else ""),
            "windows": bool((data.get("platforms") or {}).get("windows")), "storage_bytes": storage_from_requirements(minimum),
            "requirements": re.sub(r"\s+", " ", text).strip()[:600], "type": data.get("type", ""),
            "url": f"https://store.steampowered.com/app/{appid}/"}


def winget_path() -> str:
    return shutil.which("winget") or ""


def winget(args: list[str], timeout: float = 120, runner=None) -> tuple[int, str]:
    """winget with an argument list (never a shell string); the official source only; no prompts."""
    exe = winget_path() if runner is None else "winget"
    if not exe:
        raise RuntimeError("winget (Microsoft's App Installer) isn't available on this PC")
    run = runner or subprocess.run
    r = run([exe, *args, "--disable-interactivity"], capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def parse_winget_table(text: str) -> list[dict]:
    """winget's fixed-width table (Name Id Version [Match] [Source]) -> rows. Column starts come from the header line."""
    lines = [ln.rstrip() for ln in re.split(r"[\r\n]+", text or "") if ln.strip()]
    lines = [re.sub(r"^.*\x08", "", re.sub(r"^[\s\-\\|/]+(?=Name\b)", "", ln)) for ln in lines]   # spinner / progress residue
    for i, ln in enumerate(lines):
        if re.match(r"^Name\s+Id\s+Version", ln) and i + 1 < len(lines) and set(lines[i + 1].strip()) <= {"-"}:
            heads = [(m.group(0), m.start()) for m in re.finditer(r"\S+", ln)]
            rows = []
            for row in lines[i + 2:]:
                if set(row.strip()) <= {"-"} or re.match(r"^\d+ (?:upgrades|package)", row):
                    continue
                cells = {}
                for j, (h, start) in enumerate(heads):
                    end = heads[j + 1][1] if j + 1 < len(heads) else None
                    cells[h.lower()] = row[start:end].strip() if len(row) > start else ""
                if cells.get("id"):
                    rows.append(cells)
            return rows
    return []


def winget_search(query: str, runner=None) -> list[dict]:
    code, out = winget(["search", "--query", query, "--source", "winget", "--accept-source-agreements"], 60, runner)
    return parse_winget_table(out)


# ------------------------------------------------------------------------------------------------ planning
def plan_install(query: str, *, opener=None, runner=None, inv: list[App] | None = None, steam_dir: Path | None = None,
                 free_space=None, want_game: bool | None = None) -> dict:
    """Decide WHAT would be installed and from WHERE, before anything is done. Pure apart from the lookups it is given."""
    q = norm(query)
    if not q:
        return {"query": query, "ok": False, "message": "Say which app or game to install."}
    inv = inventory() if inv is None else inv
    have = match_installed(q, inv)
    if have and have[0].state == "installed":
        return {"ok": False, "already": asdict(have[0]), "message": f"{have[0].label()} is already installed."}
    game = want_game if want_game is not None else bool(GAME_WORDS.search(query)) or q not in WINGET_IDS
    plan: dict = {"query": query, "ok": False}
    if game:
        try:
            hits = steam_search(q, opener)
        except Exception as e:                                  # noqa: BLE001 - offline / store down: say so, try winget
            hits, plan["steam_error"] = [], str(e)[:120]
        exact = [h for h in hits if norm(h["name"]) == q] or [h for h in hits if norm(h["name"]).startswith(q)]
        if exact:
            pick = exact[0]
            det = {}
            try:
                det = steam_details(pick["appid"], opener)
            except Exception:                                   # noqa: BLE001
                pass
            root = steam_dir if steam_dir is not None else steam_root()
            need = int(det.get("storage_bytes") or 0)
            target = root or Path(os.environ.get("SystemDrive", "C:") + "\\")
            free = (free_space or (lambda p: shutil.disk_usage(p).free))(str(target))
            plan.update(ok=True, source="steam", id=pick["appid"], name=pick["name"], price=det.get("price") or pick["price"],
                        free=det.get("free", pick["free"]), url=f"https://store.steampowered.com/app/{pick['appid']}/",
                        steam_installed=bool(root), need_bytes=need, free_bytes=free, space_ok=(not need or free > need * 1.1),
                        requirements=det.get("requirements", ""), others=[h["name"] for h in hits[:5] if h is not pick])
            if not root:
                plan["blocker"] = "Steam isn't installed. Install Steam first (winget id Valve.Steam), then the game."
            elif not plan["space_ok"]:
                plan["blocker"] = f"Not enough space: needs about {human(need)}, {human(free)} free on {target.drive or target}."
            elif not plan["free"]:
                plan["note"] = f"It costs {plan['price']} - Steam will show the store page; Pakman never buys anything."
            return plan
    wid = WINGET_IDS.get(q)
    rows = []
    if not wid:
        try:
            rows = winget_search(query, runner)
        except Exception as e:                                  # noqa: BLE001
            plan["winget_error"] = str(e)[:160]
        exact = [r for r in rows if norm(r.get("name")) == q] or [r for r in rows if r.get("id", "").lower() == query.lower()]
        if exact:
            wid = exact[0]["id"]
            plan["name"] = exact[0]["name"]
        elif rows:
            plan["candidates"] = [f"{r.get('name')} ({r.get('id')})" for r in rows[:6]]
            plan["message"] = f"I found several packages for '{query}' - which one? " + "; ".join(plan["candidates"])
            return plan
    if wid:
        plan.update(ok=True, source="winget", id=wid, name=plan.get("name") or q.title(), free=True, price="free",
                    url=f"https://winget.run/pkg/{wid.replace('.', '/', 1)}")
        return plan
    plan["message"] = plan.get("message") or f"I couldn't find '{query}' on Steam or in winget's official catalogue."
    return plan


def install_preview(plan: dict) -> str:
    if not plan.get("ok"):
        return plan.get("message") or "nothing to install"
    if plan["source"] == "steam":
        size = f", needs about {human(plan['need_bytes'])} ({human(plan['free_bytes'])} free)" if plan.get("need_bytes") else ""
        return (f"install the game '{plan['name']}' (Steam app {plan['id']}, {plan.get('price', '')}{size}) through Steam's own "
                "install window - Steam handles your account and licence")
    return (f"install '{plan['name']}' with winget (official source, package id {plan['id']}); installing accepts that "
            "package's licence")


# ------------------------------------------------------------------------------------------------ doing
def open_uri(uri: str) -> None:
    if os.name != "nt":
        raise RuntimeError("this works in the Windows app only")
    os.startfile(uri)                                           # noqa: S606 - fixed steam:// URIs built from a numeric appid


def install(plan: dict, *, runner=None, opener_uri=None, verify=None, timeout: float = 900) -> str:
    if not plan.get("ok"):
        return plan.get("message", "nothing to install")
    if plan.get("blocker"):
        return "Not installing: " + plan["blocker"]
    if plan["source"] == "steam":
        appid = str(int(plan["id"]))                             # numeric only - nothing else reaches the URI
        (opener_uri or open_uri)(f"steam://install/{appid}")
        return (f"Steam's install window for {plan['name']} is open - press Install there (Steam asks where and confirms the "
                "licence). Say 'how's the download going' and I'll read Steam's progress. " + (plan.get("note") or ""))
    code, out = winget(["install", "--id", plan["id"], "--exact", "--source", "winget", "--accept-package-agreements",
                        "--accept-source-agreements", "--silent"], timeout, runner)
    ok = (verify or winget_installed)(plan["id"], runner)
    if ok:
        return f"Installed {plan['name']} (winget {plan['id']}) - checked: winget now lists it as installed."
    tail = " ".join(out.split()[-30:])
    return f"winget did not finish installing {plan['name']} (exit {code}). winget said: {tail}"


def winget_installed(package_id: str, runner=None) -> bool:
    code, out = winget(["list", "--id", package_id, "--exact", "--accept-source-agreements"], 60, runner)
    return any(r.get("id", "").lower() == package_id.lower() for r in parse_winget_table(out))


def uninstall_command(app: App) -> list[str] | None:
    """How to remove a registry app, as an argument list. MSI 'install/repair' switches become 'remove'."""
    if winget_path():
        return [winget_path(), "uninstall", "--product-code", app.id, "--exact", "--silent", "--disable-interactivity",
                "--accept-source-agreements"]
    cmd = app.quiet_uninstall or app.uninstall
    if not cmd:
        return None
    m = re.match(r'(?i)^\s*"?(?:[a-z]:\\windows\\system32\\)?msiexec(?:\.exe)?"?\s+/[ix]\s*(\{[0-9a-f\-]+\})', cmd)
    if m:
        return ["msiexec.exe", "/x", m.group(1), "/passive", "/norestart"]
    m = re.match(r'^\s*"([^"]+)"\s*(.*)$', cmd) or re.match(r"^\s*(\S+\.exe)\s*(.*)$", cmd, re.I)
    if not m:
        return None
    rest = m.group(2).split() if m.group(2) else []
    return [m.group(1), *rest]


def uninstall_preview(app: App) -> str:
    where = f" from {app.location}" if app.location else ""
    size = f", frees about {human(app.size_bytes)}" if app.size_bytes else ""
    how = ("through Steam (Steam asks you to confirm and deletes the game files; your Steam account and cloud saves stay)"
           if app.source == "steam" else "with its own uninstaller")
    return f"UNINSTALL {app.name}{' v' + app.version if app.version else ''}{' by ' + app.publisher if app.publisher else ''}{where}{size} - {how}"


def uninstall(app: App, *, runner=None, opener_uri=None, recheck=None, wait: float = 300, verify_seconds: float = 20) -> str:
    if app.source == "steam":
        appid = str(int(app.id))
        (opener_uri or open_uri)(f"steam://uninstall/{appid}")
        return (f"Steam's uninstall prompt for {app.name} is open - confirm it there. Ask me 'is {app.name} still installed?' "
                "and I'll check Steam's library files.")
    if app.source == "epic":
        (opener_uri or open_uri)("com.epicgames.launcher://store/library")
        return (f"{app.name} is an Epic Games title - Epic removes its games itself. I opened your Epic library: click the "
                "three dots on the game, then Uninstall. I'll check it's gone when you ask.")
    cmd = uninstall_command(app)
    if not cmd:
        return f"{app.name} has no uninstaller registered - remove it from Settings > Apps > Installed apps."
    run = runner or subprocess.run
    try:
        r = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=wait, creationflags=CREATE_NO_WINDOW)
        code = r.returncode
    except subprocess.TimeoutExpired:
        code = "timeout"
    gone = _gone(app, recheck, verify_seconds)
    if gone:
        return f"Uninstalled {app.name} - checked: it's no longer in Windows' installed apps."
    return (f"The uninstaller for {app.name} ran (exit {code}) but it's still listed as installed - it may need you to finish "
            "in its own window, or a restart.")


def _gone(app: App, recheck=None, seconds: float = 20) -> bool:
    check = recheck or (lambda: [a for a in registry_apps() if a.id == app.id and a.hive == app.hive])
    end = time.monotonic() + seconds
    while True:
        if not check():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(1.0)


def progress(query: str = "", inv: list[App] | None = None) -> str:
    games = [a for a in (inv if inv is not None else steam_games()) if a.source == "steam"]
    busy = [g for g in games if g.state != "installed"]
    if query:
        busy = [g for g in games if g in match_installed(query, games)] or busy
    if not busy:
        return "Nothing is downloading in Steam right now." if games else "I don't see a Steam library on this PC."
    return "; ".join(f"{g.name}: {g.state}" for g in busy[:6])
