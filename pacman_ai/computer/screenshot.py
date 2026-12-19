"""Windows desktop screenshot capture for PakMan."""
from __future__ import annotations

import os
import time
from pathlib import Path

from .. import paths


def capture(out: str | None = None) -> str:
    """Capture the Windows desktop through the native desktop integration."""
    if os.name != "nt":
        raise RuntimeError("PakMan screenshot capture is supported on Windows 10/11 only")
    out_path = Path(out) if out else paths.sub("screens") / f"shot_{time.strftime('%Y%m%d-%H%M%S')}.png"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    from ..winapp import desktop_win
    return desktop_win.screenshot(str(out_path))
