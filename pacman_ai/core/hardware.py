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
        return max((g["vram_gb"] for g in self.gpus), default=0.0)

    def line(self) -> str:
        g = ", ".join(f"{x['name']} ({x['vram_gb']:.0f} GB)" for x in self.gpus) or "no GPU found"
        return f"{self.cores} CPU cores, {self.ram_gb:.1f} GB RAM ({self.free_gb:.1f} GB free), {g}"


def _run(argv, timeout=6) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def detect(run=_run, which=shutil.which, meminfo=None) -> Hardware:
    hw = Hardware(cores=os.cpu_count() or 0)
    mi = meminfo
    if mi is None:
        try:
            from ..computer import sysinfo
            mi = sysinfo.meminfo()
        except Exception:  # noqa: BLE001
            mi = {}
    hw.ram_gb = mi.get("MemTotal", 0) / 1e9
    hw.free_gb = mi.get("MemAvailable", 0) / 1e9
    if which("nvidia-smi"):
        for line in run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"]).splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 3:
                try:
                    hw.gpus.append({"name": parts[0], "vram_gb": float(parts[1]) / 1024, "free_gb": float(parts[2]) / 1024})
                except ValueError:
                    pass
    elif which("rocm-smi"):
        out = run(["rocm-smi", "--showmeminfo", "vram", "--showproductname"])
        m = re.search(r"VRAM Total Memory \(B\):\s*(\d+)", out)
        if m:
            hw.gpus.append({"name": "AMD GPU", "vram_gb": int(m.group(1)) / 1e9, "free_gb": int(m.group(1)) / 1e9})
    return hw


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
        part = " (part of it could go on the GPU)" if hw.gpus else ""
        return Fit(model, need, "cpu", speed, f"runs on the CPU{part} at roughly {tps:.0f} tokens per second: " + ("fine for chat." if speed == "ok" else "slow - answers will take a while."))
    if need <= hw.ram_gb * 0.9:
        return Fit(model, need, "cpu", "slow", f"needs ~{need:.1f} GB but only {hw.free_gb:.1f} GB is free right now: close other apps or it will swap to disk and crawl.")
    return Fit(model, need, "no", "none", f"needs ~{need:.1f} GB; this machine has {hw.ram_gb:.1f} GB RAM{' and ' + format(hw.vram_gb, '.0f') + ' GB VRAM' if hw.gpus else ''}. It will not run well - pick a smaller one.")


SUGGEST = [("llama3.2:3b", 3.2), ("qwen2.5:3b", 3.1), ("llama3.1:8b", 8.0), ("qwen2.5:7b", 7.6), ("qwen2.5:14b", 14.7), ("qwen2.5:32b", 32.5)]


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
    biggest = None
    for name, _ in SUGGEST:
        f = estimate(name, hw, num_ctx)
        if f.where != "no" and f.speed in ("fast", "ok"):
            biggest = name
    if biggest and biggest not in chat:
        lines.append(f"The most capable model that should run well on this machine: {biggest}  (install: ollama pull {biggest})")
    return "\n".join(lines)
