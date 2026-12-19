"""Windows glue: where things live, how to run helper processes (also inside the packaged .exe), Ollama and GPU detection, start-with-Windows,
first-run set-up. All of it is safe to import and call on Linux (it just reports "not Windows") so it can be tested here."""
from __future__ import annotations

import json
import os
import tempfile
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..compat import CREATE_NO_WINDOW, IS_WIN, frozen

APP_NAME = "PacMan"  # legacy Windows data-folder and Run-key name; preserve existing installs
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


# ------------------------------------------------------------------------------------------------- locations
def install_dir() -> Path:
    """Where the program files are (the folder with Pakman.exe), or the project folder when run from source."""
    if frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def bundled(*parts: str) -> Path:
    """A file shipped inside the installer (Piper, voices, speech model)."""
    return install_dir().joinpath(*parts)


def data_dir() -> Path:
    """%APPDATA%\\Pakman on Windows. Settings, memory, conversations and projects live here and are never touched by updates/uninstall."""
    if os.environ.get("PACMAN_HOME"):
        return Path(os.environ["PACMAN_HOME"])
    if IS_WIN:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    return Path.home() / ".pacman"


def helper_cmd(*args: str) -> list[str]:
    """Command that runs one of Pakman's own helpers (audio recorder/player). Works from source and from the packaged exe."""
    if frozen():
        return [sys.executable, "--pm-helper", *args]
    return [sys.executable, "-m", "pacman_ai.winapp.audio", *args]


def bundled_piper() -> str | None:
    for p in (bundled("piper", "piper.exe"), bundled("piper", "piper")):
        if p.is_file():
            return str(p)
    return None


# ------------------------------------------------------------------------------------------------- Ollama + GPU
def ollama_url(cfg=None) -> str:
    return ((cfg.get("brain.ollama_url") if cfg else None) or "http://127.0.0.1:11434").rstrip("/")


def ollama_models(url: str, timeout: float = 2.0) -> list[dict] | None:
    """Installed models, or None if Ollama isn't answering."""
    try:
        with urllib.request.urlopen(url + "/api/tags", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace")).get("models", [])
    except (OSError, ValueError, urllib.error.URLError):
        return None


def find_ollama_exe() -> str | None:
    p = shutil.which("ollama")
    if p:
        return p
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            for rel in (r"Programs\Ollama\ollama.exe", r"Ollama\ollama.exe"):
                c = Path(base) / rel
                if c.is_file():
                    return str(c)
    return None


def start_ollama(cfg=None, wait: float = 20.0) -> tuple[bool, str]:
    """Make sure Ollama is answering; start it if it's installed but not running."""
    url = ollama_url(cfg)
    if ollama_models(url) is not None:
        return True, "Ollama is running"
    exe = find_ollama_exe()
    if not exe:
        return False, "Ollama isn't installed. Install it from ollama.com, then reopen Pakman."
    try:
        subprocess.Popen([exe, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
    except OSError as e:
        return False, f"couldn't start Ollama: {e}"
    end = time.time() + wait
    while time.time() < end:
        if ollama_models(url) is not None:
            return True, "started Ollama"
        time.sleep(0.5)
    return False, "Ollama was started but isn't answering yet"


def gpu_info() -> list[dict]:
    from ..core import hardware
    return hardware.detect().gpus


def recommend_model(vram_gb: float, ram_gb: float) -> str:
    """The model to suggest for this PC. Qwen3.5 (the family OpenJarvis defaults to) is far better at picking and filling
    tools than Llama 3.1, which is what makes "do simple tasks" work. Sizes: an 8 GB card (RTX 5060) runs the 9B at 4-bit with
    room for the context window; CPU-only machines get the small ones so answers don't take minutes."""
    if vram_gb >= 20:
        return "qwen3.5:27b"
    if vram_gb >= 7.5:
        return "qwen3.5:9b"
    if vram_gb >= 3.5:
        return "qwen3.5:4b"
    return "qwen3.5:4b" if ram_gb >= 16 else "qwen3.5:2b"


def environment_report(cfg=None) -> dict:
    from ..core import hardware
    hw = hardware.detect()
    models = ollama_models(ollama_url(cfg))
    names = [m.get("name", "") for m in (models or [])]
    rec = recommend_model(hw.vram_gb, hw.ram_gb)
    return {"ollama_running": models is not None, "ollama_installed": bool(find_ollama_exe()) or models is not None, "models": names,
            "gpus": hw.gpus, "ram_gb": round(hw.ram_gb, 1), "recommended": rec, "has_recommended": any(n.split(":")[0] == rec.split(":")[0] and
                                                                                                         (rec in n or n == rec) for n in names)}


# ------------------------------------------------------------------------------------------------- start with Windows
def autostart_command() -> str:
    exe = sys.executable if frozen() else f'"{sys.executable}" -m pacman_ai.winapp.launcher'
    return (f'"{exe}" --background' if frozen() else exe + " --background")


def autostart_enabled(winreg=None) -> bool:
    try:
        winreg = winreg or __import__("winreg")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except (OSError, ImportError):
        return False


def set_autostart(on: bool, winreg=None) -> bool:
    try:
        winreg = winreg or __import__("winreg")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except (OSError, ImportError):
        return False


# ------------------------------------------------------------------------------------------------- freedom
def fixed_drives() -> list[str]:
    """['C:\\', 'D:\\', ...] for the local hard drives (not network, USB sticks or CD drives)."""
    out = []
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                root = f"{chr(65 + i)}:\\"
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:           # DRIVE_FIXED
                    out.append(root)
    except Exception:  # noqa: BLE001
        pass
    return out


def windows_protected() -> list[str]:
    env = os.environ
    cands = [env.get("SystemRoot", r"C:\Windows"), env.get("ProgramFiles", r"C:\Program Files"), env.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
             env.get("ProgramData", r"C:\ProgramData"), r"C:\Recovery", r"C:\$Recycle.Bin", r"C:\System Volume Information",
             os.path.join(str(Path.home()), ".ssh"), os.path.join(str(Path.home()), "AppData", "Roaming", "Microsoft", "Credentials"),
             os.path.join(str(Path.home()), "AppData", "Local", "Microsoft", "Credentials")]
    return [c for c in dict.fromkeys(cands) if c]


def default_index_folders(home: Path | None = None) -> list[str]:
    home = home or Path.home()
    return [str(home / n) for n in ("Documents", "Desktop", "Downloads") if (home / n).is_dir()]


def apply_windows_defaults(cfg, drives: list[str] | None = None) -> list[str]:
    """ONE time (key app.windows_defaults_v5): Windows folder defaults WITHOUT widening autonomy.
      - allowed folders: your whole profile, Temp, and every local drive other than the system drive (writes there still follow
        your autonomy setting, which stays 'balanced': installs, deletions and anything risky ask first);
      - protected: Windows, Program Files, ProgramData, your saved credentials and SSH keys;
      - file search indexes Desktop/Documents/Downloads if you haven't chosen folders.
    'Autonomous' is never switched on by itself: choose it in Settings > Security > Autonomy (apply_freedom) if you want it."""
    if cfg.get("app.windows_defaults_v5", False) or cfg.get("app.freedom_v4", False):
        return []
    drives = fixed_drives() if drives is None else drives
    sysdrive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\") + "\\"
    roots = [str(Path.home()), tempfile.gettempdir()] + [d for d in drives if d.upper() != sysdrive]
    cfg.set("security.fs_roots", list(dict.fromkeys(roots)))
    cfg.set("security.protected_paths", windows_protected())
    done = [f"allowed folders: {len(roots)}, protected system folders: {len(windows_protected())} (autonomy stays as set: "
            f"{cfg.get('security.autonomy', 'balanced')})"]
    if not (cfg.get("index.folders") or []):
        folders = default_index_folders()
        if folders:
            cfg.set("index.folders", folders)
            done.append(f"file search: indexing {', '.join(Path(f).name for f in folders)}")
    cfg.set("app.windows_defaults_v5", True)
    return done


def reset_unrequested_freedom(cfg) -> list[str]:
    """ONE time (key app.consent_defaults_v5): undo defaults that older versions switched on without asking - 'autonomous' mode
    applied automatically on first launch, the automatic model download and automatic self-improvement code changes. If you
    want any of them, switch them back on in Settings; Pakman won't change them again."""
    if cfg.get("app.consent_defaults_v5", False):
        return []
    done = []
    if cfg.get("app.freedom_v4", False) and cfg.get("security.autonomy") == "autonomous":
        cfg.set("security.autonomy", "balanced")
        done.append("autonomy back to 'balanced' (older versions set 'autonomous' by themselves on first launch)")
    if cfg.get("brain.auto_download", False):
        cfg.set("brain.auto_download", False)
        done.append("automatic model download off (Pakman now asks first)")
    if cfg.get("evolve.auto_apply", False):
        cfg.set("evolve.auto_apply", False)
        done.append("self-improvement code changes now wait for your OK")
    cfg.set("app.consent_defaults_v5", True)
    return done


def apply_freedom(cfg, drives: list[str] | None = None) -> list[str]:
    """OPT-IN ONLY (never called on start-up): give Pakman the most room it can safely have on Windows.
      - autonomy "autonomous": everything up to risk 2 (open apps, change settings, write inside allowed folders, install) runs without asking.
        Risk 3 (money, sending messages, deleting, anything protected or outside the allowed folders) STILL asks you, every time.
      - allowed folders: your whole profile, Temp, and every local drive other than the system drive.
      - protected: Windows, Program Files, ProgramData, your saved credentials and SSH keys.
    If you change any of these yourself afterwards, they stay as you set them."""
    if cfg.get("app.freedom_v4", False):
        return []
    done = ["autonomy: autonomous (risky actions still ask)"]
    cfg.set("security.autonomy", "autonomous")
    drives = fixed_drives() if drives is None else drives
    sysdrive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\") + "\\"
    roots = [str(Path.home()), tempfile.gettempdir()] + [d for d in drives if d.upper() != sysdrive]
    cfg.set("security.fs_roots", list(dict.fromkeys(roots)))
    cfg.set("security.protected_paths", windows_protected())
    done.append(f"allowed folders: {len(roots)}, protected system folders: {len(windows_protected())}")
    if not (cfg.get("index.folders") or []):                      # so "find my essay about frogs" works from day one (local only, never keys or secrets)
        folders = default_index_folders()
        if folders:
            cfg.set("index.folders", folders)
            done.append(f"file search: indexing {', '.join(Path(f).name for f in folders)}")
    cfg.set("app.freedom_v4", True)
    return done


# ------------------------------------------------------------------------------------------------- first run
def first_run(cfg, home: Path | None = None) -> list[str]:
    """Idempotent set-up on every start: copy the bundled voice + speech model into the data folder (never overwriting), point settings at them,
    and use Windows-appropriate defaults. Returns a list of things it did (for the log)."""
    done: list[str] = []
    home = home or data_dir()
    for src_rel, dst_rel in (("voices", "voices"), ("models", "models")):
        src = bundled(src_rel)
        if src.is_dir():
            dst = home / dst_rel
            dst.mkdir(parents=True, exist_ok=True)
            for item in src.iterdir():
                target = dst / item.name
                if target.exists():
                    continue
                if item.is_dir():
                    shutil.copytree(item, target)
                else:
                    shutil.copy2(item, target)
                done.append(f"installed {dst_rel}/{item.name}")
    done += reset_unrequested_freedom(cfg)
    if os.name == "nt":
        done += apply_windows_defaults(cfg)
    if not cfg.get("brain.ollama_model_chosen", False):
        env = environment_report(cfg)
        installed = env["models"]
        current = cfg.get("brain.ollama_model")
        if installed and not any(current == n or current == n.split(":")[0] or n.startswith(str(current)) for n in installed):
            pick = env["recommended"] if env["has_recommended"] else installed[0]
            cfg.set("brain.ollama_model", pick)
            done.append(f"chose model {pick}")
    return done
