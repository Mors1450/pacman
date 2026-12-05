"""Webcam snapshots (one picture, only when you approve it - camera tools are HIGH risk so they ALWAYS ask). Never records in the
background. Needs ffmpeg or fswebcam (sudo apt install ffmpeg)."""
from __future__ import annotations

import glob
import shutil
import subprocess
import time

from .. import paths


def device() -> str:
    devs = sorted(glob.glob("/dev/video*"))
    if not devs:
        raise RuntimeError("no webcam found (/dev/video*)")
    return devs[0]


def snap() -> str:
    out = paths.sub("screens") / f"camera_{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    dev = device()
    if shutil.which("ffmpeg"):
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "v4l2", "-i", dev, "-frames:v", "1", "-vf", "eq=brightness=0.05", str(out)]
    elif shutil.which("fswebcam"):
        cmd = ["fswebcam", "-q", "-d", dev, "-r", "1280x720", "--no-banner", str(out)]
    else:
        raise RuntimeError("install a camera tool: sudo apt install ffmpeg   (or fswebcam)")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode or not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("camera capture failed: " + (r.stderr.strip()[:200] or "unknown error"))
    return str(out)
