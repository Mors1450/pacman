"""More natural voices. Piper (the bundled speech engine) has many voices; the 'high' ones sound clearly more human. This lists a short, curated
set and downloads one into Pakman's voices folder when you ask for it in Settings (nothing is downloaded otherwise).
The download goes to a temporary name and is only moved into place once it is complete and checked, so a dropped connection never leaves a broken voice."""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
CATALOG = [
    {"id": "en_GB-alan-medium", "label": "Alan - calm British English male (Pakman's default; dataset not licensed for commercial use)", "mb": 63},
    {"id": "en_GB-northern_english_male-medium", "label": "Northern English male (British; CC-BY-SA 4.0 dataset)", "mb": 63},
    {"id": "en_GB-cori-high", "label": "Cori - British English female, high quality", "mb": 110},
    {"id": "en_GB-alba-medium", "label": "Alba - Scottish English female", "mb": 63},
    {"id": "en_US-ryan-high", "label": "Ryan - US English male, high quality", "mb": 120},
    {"id": "en_US-lessac-high", "label": "Lessac - US English, high quality (natural female voice)", "mb": 110},
    {"id": "en_US-amy-medium", "label": "Amy - US English female", "mb": 63},
    {"id": "en_US-libritts_r-medium", "label": "LibriTTS - US English, many speakers", "mb": 80},
]
_ID = re.compile(r"^([a-z]{2})_([A-Z]{2})-([a-z0-9_]+)-(x_low|low|medium|high)$")


def valid(voice_id: str) -> bool:
    return bool(_ID.match(str(voice_id)))


def urls(voice_id: str) -> tuple[str, str]:
    m = _ID.match(str(voice_id))
    if not m:
        raise ValueError("that isn't a valid voice name")
    lang, region, name, quality = m.groups()
    stem = f"{BASE}/{lang}/{lang}_{region}/{name}/{quality}/{voice_id}"
    return stem + ".onnx", stem + ".onnx.json"


def installed(dest: Path) -> set[str]:
    return {p.stem for p in Path(dest).glob("*.onnx") if p.with_suffix(".onnx.json").exists()}


def download(voice_id: str, dest: Path, progress=None, opener=None) -> Path:
    """Fetch the voice and its settings file. `progress(pct)` is called as it goes. Returns the .onnx path."""
    onnx_url, json_url = urls(voice_id)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    opener = opener or urllib.request.urlopen
    final_json, final_onnx = dest / f"{voice_id}.onnx.json", dest / f"{voice_id}.onnx"
    parts = []
    try:
        with opener(json_url, timeout=60) as r:
            raw = r.read()
        json.loads(raw.decode("utf-8"))                                   # must be real settings, not an error page
        tj = dest / f".{voice_id}.onnx.json.part"
        tj.write_bytes(raw)
        parts.append(tj)
        to = dest / f".{voice_id}.onnx.part"
        parts.append(to)
        with opener(onnx_url, timeout=60) as r, open(to, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if progress and total:
                    progress(int(100 * got / total))
        if to.stat().st_size < 1_000_000 or (total and to.stat().st_size != total):
            raise RuntimeError("the download was cut off - try again")
        os.replace(to, final_onnx)
        os.replace(tj, final_json)
        if progress:
            progress(100)
        return final_onnx
    finally:
        for p in parts:
            try:
                p.unlink()
            except OSError:
                pass
