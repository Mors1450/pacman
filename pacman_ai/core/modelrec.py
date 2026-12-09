"""Hardware-aware local model recommendations: which Ollama models fit THIS Windows PC, for which job, and why.

Inputs are real measurements (core/hardware.detect: RAM from GlobalMemoryStatusEx, GPU/VRAM from nvidia-smi or the Windows CIM
+ driver registry) and the user's installed Ollama models. The size arithmetic is core/hardware.estimate (rough: 4-bit weights
plus runtime plus context cache), so the advice is "fits on the GPU / runs on the CPU / won't run well", never a promised speed.

Nothing here downloads anything. The GUI only pulls a model after the user presses Download AND confirms the size.
Model names are what the Ollama library publishes; availability of a tag is checked by Ollama itself at download time."""
from __future__ import annotations

from dataclasses import asdict

from . import hardware as _hw
from . import models as _models

# (model, role, what it is good at). Roles: general = main brain that picks tools; fast = quick chat; code; vision; embed.
CANDIDATES: tuple[tuple[str, str, str], ...] = (
    ("qwen3.5:2b", "general", "smallest model that still follows tool instructions"),
    ("qwen3.5:4b", "general", "good tool use for its size"),
    ("qwen3.5:9b", "general", "reliable tool picking and chat; the usual choice for an 8 GB graphics card"),
    ("qwen3.5:27b", "general", "the strongest local all-rounder here; needs a 20 GB+ graphics card to be quick"),
    ("llama3.2:3b", "fast", "very quick plain chat; Pakman uses it for simple questions while the main model stays loaded"),
    ("qwen3.5:4b", "fast", "quick chat with decent tool use"),
    ("qwen2.5-coder:7b", "code", "writes and explains code; weaker at general chat"),
    ("qwen2.5-coder:14b", "code", "stronger coding help"),
    ("qwen2.5-coder:32b", "code", "best local coding model in this list"),
    ("gemma3:4b", "vision", "lets Pakman look at screenshots and photos"),
    ("gemma3:12b", "vision", "better at reading screens and documents"),
    ("gemma3:27b", "vision", "best local image understanding in this list"),
    ("nomic-embed-text", "embed", "tiny; makes memory and document search find things by meaning"),
)
ROLE_LABEL = {"general": "Main brain", "fast": "Quick replies", "code": "Coding", "vision": "Eyes (screens and photos)",
              "embed": "Memory search"}
EMBED_GB = 0.3


def _same(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    if ":" not in b:
        return a.split(":")[0] == b
    return a == b or (a.endswith(":latest") and a[:-7] == b)


def is_installed(model: str, installed: list[str]) -> bool:
    return any(_same(m, model) or _same(model, m) for m in installed)


def _fit(model: str, hw: _hw.Hardware, num_ctx: int) -> dict:
    if _models.profile(model).embedding:
        return {"model": model, "need_gb": EMBED_GB, "where": "cpu", "speed": "fast", "note": "tiny; runs anywhere."}
    return asdict(_hw.estimate(model, hw, num_ctx))


def _good(fit: dict) -> bool:
    return fit["where"] != "no" and fit["speed"] in ("fast", "ok")


def recommend(hw: _hw.Hardware, installed: list[str] | None = None, configured: str = "", num_ctx: int = 8192) -> dict:
    """Per role, the most capable candidate that runs well here (GPU-fast beats CPU-ok), plus a verdict on each installed model."""
    installed = list(installed or [])
    recs = []
    for role in ROLE_LABEL:
        rows = [(m, why) for m, r, why in CANDIDATES if r == role]
        scored = []
        for m, why in rows:
            f = _fit(m, hw, num_ctx)
            if _good(f):
                scored.append(((1 if f["where"] == "gpu" else 0, _models.profile(m).size_b), m, why, f))
        if role == "fast":                                       # the quick model is about speed: smallest that's GPU-fast, else smallest
            scored.sort(key=lambda t: (-t[0][0], t[0][1]))
        else:
            scored.sort(key=lambda t: t[0], reverse=True)
        if not scored:
            recs.append({"role": role, "label": ROLE_LABEL[role], "model": "", "installed": False, "download_gb": None,
                         "why": "none of the suggested models for this job run well on this PC", "fit": None})
            continue
        _, m, why, f = scored[0]
        recs.append({"role": role, "label": ROLE_LABEL[role], "model": m, "installed": is_installed(m, installed),
                     "download_gb": EMBED_GB if _models.profile(m).embedding else round(_models.profile(m).size_b * 0.6, 1),
                     "why": f"{why}. This PC: {f['note']}", "fit": f})
    verdicts = [dict(_fit(m, hw, num_ctx), model=m) for m in installed if not _models.profile(m).embedding]
    advice = []
    if configured:
        cf = _fit(configured, hw, num_ctx)
        if not _good(cf):
            better = [v["model"] for v in verdicts if _good(v)]
            advice.append(f"Your main model {configured} {cf['note']}" + (f" Installed models that run well here: {', '.join(better)}." if better else ""))
    if hw.gpus and not hw.vram_gb:
        advice.append("No graphics card Ollama can use was found (integrated graphics share system memory), so models run on the processor.")
    return {"hardware": {"line": hw.line(), "ram_gb": round(hw.ram_gb, 1), "free_gb": round(hw.free_gb, 1), "cores": hw.cores,
                         "vram_gb": round(hw.vram_gb, 1), "gpus": hw.gpus},
            "recommendations": recs, "installed": verdicts, "configured": configured, "advice": advice,
            "consent": "Nothing is downloaded until you press Download and confirm."}


def text(rec: dict) -> str:
    lines = [f"This PC: {rec['hardware']['line']}."]
    lines += rec["advice"]
    for r in rec["recommendations"]:
        if not r["model"]:
            lines.append(f"{r['label']}: {r['why']}.")
            continue
        how = "installed" if r["installed"] else f"not installed, about {r['download_gb']} GB to download - only if you ask"
        lines.append(f"{r['label']}: {r['model']} ({how}) - {r['why']}")
    return "\n".join(lines)
