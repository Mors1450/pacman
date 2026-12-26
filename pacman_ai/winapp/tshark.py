"""Wireshark/tshark capture integration for troubleshooting this PC (blueprint 414).

* `find()`: tshark.exe on PATH or in the Wireshark install folder. Pakman never installs Wireshark or Npcap itself.
* `interfaces()`: `tshark -D`, the adapters Npcap can capture on.
* `capture(...)`: a bounded capture (at most 5 minutes / 100,000 packets / 200 MB) on ONE of this PC's adapters, into
  Documents\\Pakman\\Captures, then a header-only summary (winapp/pcapread.py). The tool is risk 3, so Guardian asks every
  time: a capture can contain other people's traffic on a shared network and plain-text data.
Arguments go to tshark as a list (no shell). A capture filter (BPF) is checked against a conservative character set and
passed as one argument.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

MAX_SECONDS, MAX_PACKETS, MAX_MB = 300, 100_000, 200
_BPF_OK = re.compile(r"^[A-Za-z0-9 .:/\-()!&|<>=\[\]]{1,200}$")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find() -> str:
    hit = shutil.which("tshark")
    if hit:
        return hit
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        if base:
            cand = Path(base) / "Wireshark" / "tshark.exe"
            if cand.is_file():
                return str(cand)
    return ""


def _run(args, timeout, run=None):
    if run:
        return run(args, timeout)
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
    return p.returncode, p.stdout, p.stderr


def interfaces(exe: str = "", run=None) -> list[dict]:
    exe = exe or find()
    if not exe:
        return []
    code, out, _err = _run([exe, "-D"], 20, run)
    items = []
    for line in (out or "").splitlines():
        m = re.match(r"^\s*(\d+)\.\s+(\S+)(?:\s+\((.+)\))?\s*$", line)
        if m:
            items.append({"number": int(m.group(1)), "device": m.group(2), "name": m.group(3) or m.group(2)})
    return items


def pick(items: list[dict], want: str) -> dict | None:
    want = (want or "").strip().lower()
    if not items:
        return None
    if not want:
        for pref in ("wi-fi", "wifi", "wireless", "ethernet"):
            for it in items:
                if pref in it["name"].lower() and "virtual" not in it["name"].lower():
                    return it
        return None                                    # don't guess the adapter
    if want.isdigit():
        return next((it for it in items if it["number"] == int(want)), None)
    hits = [it for it in items if want in it["name"].lower() or want == it["device"].lower()]
    return hits[0] if len(hits) == 1 else None


def status(run=None) -> str:
    exe = find()
    if not exe:
        return ("Wireshark (tshark) isn't installed, so I can't capture packets. If you want that, install Wireshark from "
                "wireshark.org with Npcap ticked, then ask again. I can still read a .pcap/.pcapng file you already have.")
    items = interfaces(exe, run)
    if not items:
        return (f"tshark is at {exe}, but it sees no adapters to capture on. That usually means Npcap isn't installed or is "
                "set to admin-only; reinstall Npcap from the Wireshark installer.")
    return f"tshark is at {exe}. Adapters:\n" + "\n".join(f"  {it['number']}. {it['name']}" for it in items)


def capture(interface: str = "", seconds: int = 30, packets: int = 0, capture_filter: str = "", folder: Path | None = None,
            run=None, should_stop=None) -> str:
    exe = find()
    if not exe:
        return status(run)
    items = interfaces(exe, run)
    it = pick(items, interface)
    if it is None:
        names = ", ".join(f"{i['number']} ({i['name']})" for i in items) or "none"
        return f"Which adapter? I won't guess. Available: {names}."
    try:
        seconds = max(1, min(int(seconds or 30), MAX_SECONDS))
        packets = max(0, min(int(packets or 0), MAX_PACKETS))
    except (TypeError, ValueError):
        return "Seconds and packets must be numbers."
    capture_filter = (capture_filter or "").strip()
    if capture_filter and not _BPF_OK.match(capture_filter):
        return "That capture filter has characters I won't pass on. Use plain BPF like 'port 53' or 'host 192.168.1.1'."
    if should_stop and should_stop():
        return "Emergency Stop is on; no capture started."
    if folder is None:
        from pacman_ai.paths import known_folder
        folder = known_folder("documents") / "Pakman" / "Captures"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / time.strftime("capture-%Y%m%d-%H%M%S.pcapng")
    args = [exe, "-i", it["device"], "-a", f"duration:{seconds}", "-a", f"filesize:{MAX_MB * 1024}", "-w", str(out), "-q"]
    if packets:
        args += ["-c", str(packets)]
    if capture_filter:
        args += ["-f", capture_filter]
    try:
        code, _o, err = _run(args, seconds + 30, run)
    except subprocess.TimeoutExpired:
        return f"The capture didn't finish in {seconds + 30} s, so I stopped waiting. Partial file (if any): {out}"
    except OSError as e:
        return f"Couldn't start tshark: {e}"
    if not out.is_file() or out.stat().st_size == 0:
        detail = (err or "").strip().splitlines()[-1:] or ["no output"]
        return f"The capture didn't produce a file (tshark exit {code}: {detail[0][:200]})."
    from pacman_ai.winapp import pcapread
    try:
        summary = pcapread.describe(pcapread.summarize(out))
    except pcapread.CaptureError as e:
        summary = f"(saved, but I couldn't summarise it: {e})"
    return f"Captured {seconds} s on {it['name']} into {out}.\n{summary}"
