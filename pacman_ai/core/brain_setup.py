"""Brain setup helper: finds Ollama, recommends a model that fits this machine's RAM, pulls it and points Pakman at it."""
from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request


def ram_gb() -> float:
    from ..compat import total_ram_bytes
    b = total_ram_bytes()                                  # GlobalMemoryStatusEx (Windows)
    return b / 1073741824 if b else 8.0


def recommend(gb: float) -> tuple[str, str]:
    if gb < 6:
        return "llama3.2:3b", "small and quick; fine for simple tasks"
    if gb < 12:
        return "llama3.1:8b", "good all-rounder for 8-12 GB of RAM"
    if gb < 24:
        return "qwen2.5:14b", "noticeably smarter; needs ~10 GB free"
    return "qwen2.5:32b", "strongest local option; needs ~20 GB free"


def installed_models(url: str) -> list[str] | None:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=3) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except Exception:
        return None


def run(cfg, say=print, ask=input) -> int:
    say("\n  Pakman brain setup\n  " + "-" * 40)
    url = cfg.get("brain.ollama_url")
    have = installed_models(url)
    if have is None:
        if not shutil.which("ollama"):
            say("  Ollama (the local AI runner) isn't installed.\n"
                "  Install it from https://ollama.com/download/windows  (or: winget install Ollama.Ollama)\n"
                "  then run this again:  pacman-ai brain")
            say("  Or use Claude instead:  pacman-ai vault set anthropic_api_key")
            return 1
        say("  Ollama is installed but not running. Start Ollama from the Start menu (or run:  ollama serve), then run this again.")
        return 1
    gb = ram_gb()
    model, why = recommend(gb)
    try:                                                    # measured GPU + RAM beat the RAM-only rule of thumb (core/modelrec.py)
        from . import hardware, modelrec
        hw = hardware.detect()
        rec = next((r for r in modelrec.recommend(hw, have)["recommendations"] if r["role"] == "general" and r["model"]), None)
        if rec:
            model, why = rec["model"], rec["why"]
        say(f"  This PC: {hw.line()}.")
    except Exception:  # noqa: BLE001
        say(f"  This machine has about {gb:.0f} GB RAM.")
    say(f"  Recommended model: {model} ({why}).")
    say(f"  Installed models: {', '.join(have) or 'none'}")
    choice = ask(f"  Model to use [{model}]: ").strip() or model
    if not any(m == choice or m.split(":")[0] == choice for m in have):
        if ask(f"  '{choice}' isn't downloaded. Pull it now (several GB)? [Y/n] ").strip().lower() == "n":
            return 1
        if subprocess.run(["ollama", "pull", choice]).returncode:
            say("  pull failed")
            return 1
    cfg.set("brain.ollama_model", choice)
    say(f"  Pakman will now think with {choice}. Try:  pacman-ai ask \"explain what you can do\"")
    return 0
