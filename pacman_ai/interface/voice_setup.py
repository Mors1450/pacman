"""One-command voice setup: installs vosk + piper-tts and downloads a speech-recognition model and a Piper voice.
Downloads happen over HTTPS from the projects' own hosts; archives are extracted with path-traversal protection."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .. import paths

VOSK_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
# Ryan High is a natural-sounding male voice and the default Jarvis-style voice.
PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/ryan/high/"
PIPER_FILES = ("en_US-ryan-high.onnx", "en_US-ryan-high.onnx.json")


# Extra Piper voices. Folder names were checked against the public rhasspy/piper-voices listing on 2026-12-05 (alan/medium files, northern_english_male/medium,
# lessac/medium, ryan/high exist); the repo can still reorganise later, in which case a 404 just means the name moved.
VOICES = {
    "alan": ("en/en_GB/alan/medium/", "en_GB-alan-medium", "calm British male (the default)"),
    "northern": ("en/en_GB/northern_english_male/medium/", "en_GB-northern_english_male-medium", "Northern English male"),
    "lessac": ("en/en_US/lessac/medium/", "en_US-lessac-medium", "clear American"),
    "ryan": ("en/en_US/ryan/high/", "en_US-ryan-high", "natural American male, high quality (Jarvis-style default)"),
}
VOICE_HOST = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


def voice_urls(key: str) -> list[tuple[str, str]]:
    """[(url, filename)] for a catalog voice; ValueError for an unknown name (so a typo can never build a weird URL)."""
    if key not in VOICES:
        raise ValueError(f"unknown voice '{key}'. Choose from: {', '.join(VOICES)}")
    path, base, _ = VOICES[key]
    return [(f"{VOICE_HOST}{path}{base}{ext}", base + ext) for ext in (".onnx", ".onnx.json")]


def install_voice(key: str, say=print) -> str:
    voices = paths.sub("voices")
    for url, fname in voice_urls(key):
        if not (voices / fname).exists():
            _download(url, voices / fname, say)
    return VOICES[key][1]


def safe_extract(zip_path: Path, dest: Path) -> list[str]:
    """Extract a zip, refusing any member that would land outside `dest` (zip-slip)."""
    dest = dest.resolve()
    names = []
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if dest != target and dest not in target.parents:
                raise ValueError(f"unsafe path in archive: {info.filename}")
            names.append(info.filename)
        z.extractall(dest)
    return names


def _download(url: str, dest: Path, say) -> None:
    say(f"  downloading {url.split('/')[-1]} ...")
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "pacman-ai"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    os.replace(tmp, dest)


def run(say=print, ask=input, do_pip: bool = True) -> int:
    say("\n  Pakman voice setup\n  " + "-" * 40)
    if do_pip:
        if ask("  Install the Python packages vosk + piper-tts (pip, user install)? [Y/n] ").strip().lower() != "n":
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--user", "--break-system-packages", "vosk", "piper-tts"])
            say("  packages installed" if r.returncode == 0 else
                "  pip failed - try:  pipx install vosk   or use a venv.  (espeak voice still works without Piper.)")
    models = paths.sub("models")
    voices = paths.sub("voices")
    try:
        if not any(models.glob("vosk*")):
            with tempfile.TemporaryDirectory() as td:
                z = Path(td) / "vosk.zip"
                _download(VOSK_URL, z, say)
                safe_extract(z, models)
            say("  speech model installed")
        else:
            say("  speech model already present")
        for name in PIPER_FILES:
            if not (voices / name).exists():
                _download(PIPER_BASE + name, voices / name, say)
        say("  Piper voice installed (Ryan High - natural male voice)")
    except Exception as e:  # noqa: BLE001
        say(f"  download failed: {type(e).__name__}: {e}\n  You can place a Vosk model in {models} and a Piper .onnx voice in {voices} manually.")
        return 1
    missing = [t for t in ("arecord", "aplay") if not shutil.which(t)]
    if missing:
        say("  also run: sudo apt install alsa-utils")
    say("\n  Done. Turn it on:  pacman-ai config set voice.enabled true   (or /voice on in the dashboard)\n"
        "  Test the voice:    pacman-ai say \"Good evening, sir. All systems are online.\"")
    return 0
