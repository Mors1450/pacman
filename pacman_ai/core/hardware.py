"""Will this model actually run on THIS machine, and how fast? Reads RAM, CPU and GPU/VRAM and does honest arithmetic.

RAM is not VRAM and neither is disk. A model loads into GPU memory if it fits there, otherwise into system RAM (much slower), and not at
all if neither has room. Numbers are ROUGH (4-bit quantised weights ~0.6 GB per billion parameters, plus the context window) - good enough to
say "fine", "slow" or "won't run", not to promise a tokens-per-second figure."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

from . import models as _models


@dataclass
class Hardware:
    ram_gb: float = 0.0
    free_gb: float = 0.0
    cores: int = 0
    gpus: list = field(default_factory=list)       # [{"name": str, "vram_gb": float, "free_gb": float}]

    @property
    def vram_gb(self) -> float:
        """Dedicated memory of the biggest GPU Ollama can use (integrated graphics and unsupported GPUs don't count)."""
        return max((g["vram_gb"] for g in self.gpus if g.get("accel", "cuda") != "none"), default=0.0)

    def line(self) -> str:
        g = ", ".join(f"{x['name']} ({x['vram_gb']:.0f} GB)" if not x.get("integrated") else f"{x['name']} (integrated, shares RAM)"
                      for x in self.gpus) or "no GPU found"
        return f"{self.cores} CPU cores, {self.ram_gb:.1f} GB RAM ({self.free_gb:.1f} GB free), {g}"


def _run(argv, timeout=6) -> str:
    try:
        from ..compat import CREATE_NO_WINDOW
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0).stdout   # 0 only for the unit-test container
    except (OSError, subprocess.SubprocessError, ImportError):
        return ""


# Windows without nvidia-smi: every display adapter from CIM, with the real dedicated memory from the driver's registry key.
# Win32_VideoController.AdapterRAM is a 32-bit field (it tops out at 4 GB), so HardwareInformation.qwMemorySize wins when present.
_GPU_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$reg = @{}
Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}' | ForEach-Object {
  $p = Get-ItemProperty $_.PSPath
  $q = 0
  try { $q = [int64]$p.'HardwareInformation.qwMemorySize' } catch { $q = 0 }
  if (-not $q) { try { $m = $p.'HardwareInformation.MemorySize'; if ($m -is [byte[]]) { $q = [BitConverter]::ToUInt32($m, 0) } else { $q = [int64]$m } } catch { $q = 0 } }
  if ($p.DriverDesc -and $q) { $reg[[string]$p.DriverDesc] = $q }
}
@(Get-CimInstance Win32_VideoController | ForEach-Object {
  $n = [string]$_.Name
  [pscustomobject]@{ name = $n; adapter_ram = [int64]$_.AdapterRAM; reg_bytes = [int64]$(if ($reg.ContainsKey($n)) { $reg[$n] } else { 0 }); pnp = [string]$_.PNPDeviceID }
}) | ConvertTo-Json -Compress
"""

_VENDORS = {"VEN_10DE": "nvidia", "VEN_1002": "amd", "VEN_1022": "amd", "VEN_8086": "intel", "VEN_1414": "microsoft"}
_IGPU = re.compile(r"\b(?:UHD|HD Graphics|Iris|Radeon\(TM\) Graphics|Radeon Graphics|Vega \d+ Graphics|Radeon \d{3}M|Basic Display|Basic Render)\b", re.I)


def classify_gpu(name: str, pnp: str = "") -> dict:
    """Vendor, integrated-or-dedicated, and whether Ollama can run models on it on Windows (CUDA for NVIDIA; ROCm only for supported
    Radeon cards; integrated graphics share system RAM and are not counted as VRAM)."""
    vendor = next((v for k, v in _VENDORS.items() if k in (pnp or "").upper()), "")
    low = (name or "").lower()
    if not vendor:
        vendor = "nvidia" if "nvidia" in low else "amd" if ("amd" in low or "radeon" in low) else "intel" if "intel" in low else \
            "microsoft" if "microsoft" in low else "other"
    integrated = bool(_IGPU.search(name or "")) or vendor == "microsoft" or (vendor == "intel" and "arc" not in low)
    accel = "cuda" if vendor == "nvidia" else "rocm" if (vendor == "amd" and not integrated) else "none"
    return {"vendor": vendor, "integrated": integrated, "accel": accel}


def _windows_gpus(run) -> list[dict]:
    import json
    out = run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _GPU_PS], timeout=20)
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        return []
    rows = [rows] if isinstance(rows, dict) else rows if isinstance(rows, list) else []
    gpus = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("name"):
            continue
        reg, cim = int(r.get("reg_bytes") or 0), int(r.get("adapter_ram") or 0)
        c = classify_gpu(str(r["name"]), str(r.get("pnp") or ""))
        total = (reg or max(cim, 0)) / 1073741824
        gpus.append({"name": str(r["name"]), "vram_gb": 0.0 if c["integrated"] else round(total, 1),
                     "free_gb": 0.0 if c["integrated"] else round(total, 1),          # CIM can't say what's free; treat as total
                     "source": "registry" if reg else "cim", "approx_free": True, **c})
    return gpus


def detect(run=_run, which=shutil.which, meminfo=None) -> Hardware:
    """RAM from GlobalMemoryStatusEx (compat.win_memory); GPUs from nvidia-smi when the NVIDIA driver is installed, otherwise from a
    read-only PowerShell CIM + registry query. Nothing is changed and nothing is downloaded."""
    hw = Hardware(cores=os.cpu_count() or 0)
    mi = meminfo
    if mi is None:
        try:
            from ..compat import win_memory
            mi = win_memory()
        except Exception:  # noqa: BLE001
            mi = {}
    hw.ram_gb = mi.get("MemTotal", 0) / 1e9
    hw.free_gb = mi.get("MemAvailable", 0) / 1e9
    if which("nvidia-smi"):
        for line in run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"]).splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 3:
                try:
                    hw.gpus.append({"name": parts[0], "vram_gb": float(parts[1]) / 1024, "free_gb": float(parts[2]) / 1024,
                                    "source": "nvidia-smi", "vendor": "nvidia", "integrated": False, "accel": "cuda"})
                except ValueError:
                    pass
    if not hw.gpus:
        hw.gpus = _windows_gpus(run)
    if run is _run and meminfo is None:                     # a real detection: remember it for the router (see cached())
        import time
        _CACHE["hw"] = (time.time(), hw)
    return hw


_CACHE: dict = {}


def cached(max_age: float = 600.0) -> Hardware | None:
    """The last detection if it is recent; None otherwise. Never runs detection itself (callers on the hot path stay fast)."""
    import time
    hit = _CACHE.get("hw")
    return hit[1] if hit and time.time() - hit[0] < max_age else None


def detect_cached(max_age: float = 600.0) -> Hardware:
    return cached(max_age) or detect()


@dataclass
class Fit:
    model: str
    need_gb: float
    where: str            # gpu | cpu | no
    speed: str            # fast | ok | slow | none
    note: str


def estimate(model: str, hw: Hardware, num_ctx: int = 8192) -> Fit:
    size = _models.profile(model).size_b
    if not size:
        return Fit(model, 0.0, "cpu", "ok", "I can't tell this model's size from its name, so I can't estimate it.")
    need = size * 0.6 + 0.6 + num_ctx / 8192 * 0.7          # weights + runtime + context cache
    if hw.vram_gb and need <= hw.vram_gb * 0.92:
        return Fit(model, need, "gpu", "fast", f"fits in GPU memory ({need:.1f} of {hw.vram_gb:.0f} GB): fast.")
    if need <= max(hw.free_gb, 0.0) * 0.9:
        # CPU generation is bounded by memory bandwidth: roughly ~20 GB/s -> tokens/s ~ 20 / weights
        tps = 20.0 / max(need - 1.3, 0.5)
        speed = "ok" if tps >= 8 else "slow"
        part = " (part of it could go on the GPU)" if hw.vram_gb else ""
        return Fit(model, need, "cpu", speed, f"runs on the CPU{part} at roughly {tps:.0f} tokens per second: " + ("fine for chat." if speed == "ok" else "slow - answers will take a while."))
    if need <= hw.ram_gb * 0.9:
        return Fit(model, need, "cpu", "slow", f"needs ~{need:.1f} GB but only {hw.free_gb:.1f} GB is free right now: close other apps or it will swap to disk and crawl.")
    return Fit(model, need, "no", "none", f"needs ~{need:.1f} GB; this machine has {hw.ram_gb:.1f} GB RAM{' and ' + format(hw.vram_gb, '.0f') + ' GB VRAM' if hw.gpus else ''}. It will not run well - pick a smaller one.")


def report(hw: Hardware, installed: list[str], configured: str, num_ctx: int = 8192) -> str:
    chat = [m for m in installed if not _models.profile(m).embedding]
    lines = [f"This machine: {hw.line()}."]
    if configured:
        f = estimate(configured, hw, num_ctx)
        lines.append(f"Your model ({configured}): {f.note}")
    fits = [(estimate(m, hw, num_ctx), m) for m in chat]
    good = [m for f, m in fits if f.where != "no" and f.speed in ("fast", "ok")]
    if chat and not good:
        lines.append("None of your installed models will run comfortably here.")
    elif good and configured and estimate(configured, hw, num_ctx).speed in ("slow", "none"):
        best = max(good, key=lambda m: _models.profile(m).size_b)
        lines.append(f"Best installed model that runs well here: {best}  (set it with: pacman-ai config set brain.ollama_model {best})")
    from . import modelrec                                   # per-job suggestions that fit this PC (core/modelrec.py)
    for r in modelrec.recommend(hw, installed, configured, num_ctx)["recommendations"]:
        if r["model"] and not r["installed"] and r["role"] in ("general", "fast"):
            lines.append(f"{r['label']} that should run well here: {r['model']} (about {r['download_gb']} GB; only downloaded if you ask: "
                         f"ollama pull {r['model']})")
    return "\n".join(lines)
