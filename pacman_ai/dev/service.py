"""Autostart: run Pakman's background daemon as a systemd *user* service (starts at login, restarts itself if it crashes)
and, optionally, open the desktop window at login.

Nothing here needs root. `render_*` are pure functions (testable); `install`/`uninstall` take a `run` callable so the
systemctl calls can be faked in tests."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

from .. import paths

UNIT_NAME = "pacman-daemon.service"
DESKTOP_NAME = "pacman-ai.desktop"
JARVIS_DESKTOP = "pacman-jarvis.desktop"


def _q(s: str) -> str:
    """Quote one argument for a systemd ExecStart line (spaces, quotes and % are special there)."""
    s = str(s).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"' if any(c in s for c in " \t'\"$;") else s


def launcher_command(bin_path: str | None = None) -> list[str]:
    """How to start Pakman: the installed launcher if there is one, else this Python + module (works from any folder)."""
    if bin_path:
        return [bin_path]
    installed = Path.home() / ".local/bin/pacman-ai"
    if installed.exists() and os.access(installed, os.X_OK):
        return [str(installed)]
    return [sys.executable, "-m", "pacman_ai"]


def render_unit(cmd: list[str], workdir: str | None = None) -> str:
    workdir = workdir or str(paths.PROJECT_DIR)
    exec_line = " ".join(_q(c) for c in cmd + ["daemon"])
    return (
        "[Unit]\n"
        "Description=Pakman - personal AI assistant (background: reminders, security monitor, automations)\n"
        "After=network-online.target\n"
        "StartLimitIntervalSec=300\n"
        "StartLimitBurst=10\n"
        "\n[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={_q(workdir)}\n"
        f"ExecStart={exec_line}\n"
        "Restart=always\n"
        "RestartSec=5\n"
        "Nice=5\n"
        "Environment=PYTHONUNBUFFERED=1\n"
        "\n[Install]\n"
        "WantedBy=default.target\n")


def render_desktop(cmd: list[str], command: str = "window") -> str:
    exec_line = " ".join(shlex.quote(c) for c in cmd + [command])
    return ("[Desktop Entry]\nType=Application\nName=Pakman\nComment=Personal AI assistant\n"
            f"Exec={exec_line}\nIcon=utilities-terminal\nTerminal=false\nCategories=Utility;\n"
            "X-GNOME-Autostart-enabled=true\nStartupNotify=false\n")


def _dirs(home: Path | None = None) -> tuple[Path, Path]:
    h = home or Path.home()
    return h / ".config/systemd/user", h / ".config/autostart"


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=30)
        return r.returncode, (r.stdout + r.stderr).strip()
    except FileNotFoundError:
        return 127, f"{argv[0]} not found"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def install(bin_path: str | None = None, window: bool = False, boot: bool = False, run=_run,
            home: Path | None = None, workdir: str | None = None) -> list[str]:
    """Write the unit (and optional desktop autostart), then enable + start it. Returns human-readable lines."""
    cmd = launcher_command(bin_path)
    sysd, auto = _dirs(home)
    sysd.mkdir(parents=True, exist_ok=True)
    unit = sysd / UNIT_NAME
    unit.write_text(render_unit(cmd, workdir), encoding="utf-8")
    out = [f"wrote {unit}"]
    rc, msg = run(["systemctl", "--user", "daemon-reload"])
    if rc == 127:
        return out + ["systemd isn't available here, so I can't autostart it. Start it yourself with: pacman-ai daemon"]
    rc, msg = run(["systemctl", "--user", "enable", "--now", UNIT_NAME])
    out.append("background service enabled and started - it now starts at login and restarts itself if it crashes"
               if rc == 0 else f"couldn't enable the service ({msg or 'unknown error'}). Try: systemctl --user enable --now {UNIT_NAME}")
    if window:
        auto.mkdir(parents=True, exist_ok=True)
        (auto / DESKTOP_NAME).write_text(render_desktop(cmd), encoding="utf-8")
        out.append(f"the Pakman window will open at login ({auto / DESKTOP_NAME})")
    if boot:
        rc, msg = run(["loginctl", "enable-linger", os.environ.get("USER") or ""])
        out.append("runs from boot, even before you log in" if rc == 0 else f"couldn't enable start-at-boot ({msg})")
    return out


def uninstall(run=_run, home: Path | None = None) -> list[str]:
    sysd, auto = _dirs(home)
    out = []
    run(["systemctl", "--user", "disable", "--now", UNIT_NAME])
    for p in (sysd / UNIT_NAME, auto / DESKTOP_NAME):
        if p.exists():
            p.unlink()
            out.append(f"removed {p}")
    run(["systemctl", "--user", "daemon-reload"])
    return out or ["nothing was installed"]


def status(run=_run, home: Path | None = None) -> dict:
    sysd, auto = _dirs(home)
    rc, active = run(["systemctl", "--user", "is-active", UNIT_NAME])
    rc2, enabled = run(["systemctl", "--user", "is-enabled", UNIT_NAME])
    return {"unit_file": (sysd / UNIT_NAME).exists(), "active": active.strip() if rc != 127 else "no systemd",
            "enabled": enabled.strip() if rc2 != 127 else "no systemd", "window_autostart": (auto / DESKTOP_NAME).exists()}


def install_jarvis_autostart(bin_path: str | None = None, home: Path | None = None) -> list[str]:
    """Open the full-screen Pakman (`pacman-ai jarvis`) when you log in to the desktop. A plain autostart file: no root, no systemd."""
    cmd = launcher_command(bin_path)
    _sysd, auto = _dirs(home)
    auto.mkdir(parents=True, exist_ok=True)
    f = auto / JARVIS_DESKTOP
    f.write_text(render_desktop(cmd, "jarvis"), encoding="utf-8")
    return [f"Pakman will open full-screen when you log in ({f})", "Undo: pacman-ai jarvis --no-autostart"]


def remove_jarvis_autostart(home: Path | None = None) -> list[str]:
    _sysd, auto = _dirs(home)
    f = auto / JARVIS_DESKTOP
    if f.exists():
        f.unlink()
        return [f"removed {f}"]
    return ["it wasn't set to start at login"]
