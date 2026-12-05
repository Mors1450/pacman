"""Writes dist/latest.json (what the in-app updater reads) and dist/PacMan-Setup.exe.sha256.
Usage: python make_manifest.py <version> <download-url-of-PacMan-Setup.exe>"""
import hashlib
import json
import sys
from pathlib import Path

version, url = sys.argv[1], sys.argv[2]
exe = Path(__file__).resolve().parents[1] / "dist" / "PacMan-Setup.exe"
h = hashlib.sha256(exe.read_bytes()).hexdigest()
(exe.parent / "latest.json").write_text(json.dumps({"version": version, "url": url, "sha256": h, "notes": f"PacMan {version}"}, indent=2))
(exe.parent / "PacMan-Setup.exe.sha256").write_text(f"{h} *PacMan-Setup.exe\n")
print("sha256", h)
