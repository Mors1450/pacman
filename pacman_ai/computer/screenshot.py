"""Screenshots via whichever capture tool is installed (grim for Wayland; scrot/maim/gnome-screenshot/
spectacle/ImageMagick for X11)."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from .. import paths
from .apps import _gui_env

TOOLS = [
    ("grim", lambda out: ["grim", out], "WAYLAND_DISPLAY"),
    ("scrot", lambda out: ["scrot", "-o", out], None),
    ("maim", lambda out: ["maim", out], None),
    ("gnome-screenshot", lambda out: ["gnome-screenshot", "-f", out], None),
    ("spectacle", lambda out: ["spectacle", "-b", "-n", "-f", "-o", out], None),
    ("import", lambda out: ["import", "-window", "root", out], None),
]


def capture(out: str | None = None) -> str:
    out_path = Path(out) if out else paths.sub("screens") / f"shot_{time.strftime('%Y%m%d-%H%M%S')}.png"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        from ..winapp import desktop_win
        return desktop_win.screenshot(str(out_path))
    wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
    ordered = sorted(TOOLS, key=lambda t: 0 if (t[2] and wayland) else 1)
    for name, build, _ in ordered:
        if shutil.which(name):
            r = subprocess.run(build(str(out_path)), capture_output=True, text=True, env=_gui_env(), timeout=30)
            if r.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0:
                return str(out_path)
    raise RuntimeError("no working screenshot tool found - install one: sudo apt install scrot  (Wayland: grim)")
