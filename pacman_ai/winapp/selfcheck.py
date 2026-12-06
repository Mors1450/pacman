"""Start-up self-check: finds broken audio, missing parts and mismatched installs BEFORE they bite, and says exactly what to do.
Each check returns {"name", "ok", "detail", "fix"}; `fix` is the id of a one-click repair the GUI offers (or "")."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .. import __version__, paths
from . import platform as P


# What kind of problem a failed check is, so optional extras are never shown as threats.
OPTIONAL = {"Voice (Piper)", "Graphics card", "AI on graphics card"}
PROBLEM = {"Data folder", "Installed version", "One copy only"}


def category(name: str) -> str:
    return "optional" if name in OPTIONAL else "problem" if name in PROBLEM else "setup"


def _c(name: str, ok: bool, detail: str, fix: str = "") -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail, "fix": "" if ok else fix, "cat": category(name)}


def run(app, devices_fn=None) -> list[dict]:
    cfg = app.cfg
    out: list[dict] = []
    # --- installation integrity: one program, one version
    vf = P.install_dir() / "version.txt"
    if vf.exists():
        try:
            v = vf.read_text(encoding="utf-8").strip()
            out.append(_c("Installed version", v == __version__, f"installer says {v}, running code says {__version__}", "reinstall"))
        except OSError:
            pass
    stamp = paths.file("installed_from.json")
    here = str(P.install_dir())
    try:
        prev = json.loads(stamp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prev = {}
    if prev.get("path") and prev["path"].lower() != here.lower() and Path(prev["path"]).exists():
        out.append(_c("One copy only", False, f"this PacMan runs from {here} but you also have one at {prev['path']} - they share your memory, which is confusing", "forget_other_copy"))
    else:
        out.append(_c("One copy only", True, here))
    try:
        stamp.write_text(json.dumps({"path": here, "version": __version__, "ts": time.time()}), encoding="utf-8")
    except OSError:
        pass
    # --- speech
    try:
        import vosk  # noqa: F401
        out.append(_c("Speech recognition engine", True, "Vosk is available"))
    except Exception as e:  # noqa: BLE001
        out.append(_c("Speech recognition engine", False, f"Vosk can't load ({e})", "reinstall"))
    model = app.voice._model_path() if app.voice else None
    if app.voice is None:
        from ..interface.voice import Voice
        model = Voice(cfg, lambda *_: None)._model_path()
    out.append(_c("Speech model", bool(model), model or "no speech model found in the data folder", "reinstall"))
    # --- audio devices
    try:
        devs = (devices_fn or __import__("pacman_ai.winapp.audio", fromlist=["x"]).list_devices)()
        out.append(_c("Microphone", bool(devs["inputs"]), f"{len(devs['inputs'])} found" + (f", default: {next((d['name'] for d in devs['inputs'] if d['default']), 'none')}" if devs["inputs"] else ""), "open_mic_privacy"))
        out.append(_c("Speakers", bool(devs["outputs"]), f"{len(devs['outputs'])} found" + (f", default: {next((d['name'] for d in devs['outputs'] if d['default']), 'none')}" if devs["outputs"] else ""), "open_sound_settings"))
        for kind, key in (("inputs", "audio.input_device"), ("outputs", "audio.output_device")):
            want = str(cfg.get(key, "auto") or "auto")
            if want not in ("auto", "default") and not any(want.lower() in d["name"].lower() for d in devs[kind]):
                out.append(_c(f"Chosen {'microphone' if kind == 'inputs' else 'speaker'}", False, f"'{want}' isn't connected right now", "audio_auto"))
    except Exception as e:  # noqa: BLE001
        out.append(_c("Audio system", False, f"can't list audio devices ({e})", "reinstall"))
    out.append(_c("Voice (Piper)", bool(P.bundled_piper()), "Piper neural voice is bundled" if P.bundled_piper() else "Piper isn't installed; using the Windows voice", ""))
    # --- AI
    env = P.environment_report(cfg)
    out.append(_c("Ollama", env["ollama_running"], "running" if env["ollama_running"] else ("installed but not running" if env["ollama_installed"] else "not installed (ollama.com)"),
                  "start_ollama" if env["ollama_installed"] else "get_ollama"))
    if env["ollama_running"]:
        cur = str(cfg.get("brain.ollama_model"))
        have = any(n == cur or n.split(":")[0] == cur.split(":")[0] for n in env["models"])
        out.append(_c("AI model", have, f"{cur} is installed" if have else f"{cur} isn't installed (installed: {', '.join(env['models']) or 'none'})", "pull_model"))
    g = env["gpus"]
    out.append(_c("Graphics card", bool(g), (f"{g[0]['name']} ({g[0]['vram_gb']:.0f} GB)" if g else "no NVIDIA GPU detected - AI will run on the CPU (slower)"), ""))
    if env["ollama_running"] and g:
        try:                                                # is the loaded model really on the graphics card? (CPU inference = slow replies + a busy llama-server)
            import json as _j
            import urllib.request as _u
            with _u.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as r:
                loaded = _j.loads(r.read().decode("utf-8")).get("models") or []
            if loaded:
                size = sum(m.get("size", 0) for m in loaded) or 1
                vram = sum(m.get("size_vram", 0) for m in loaded)
                pct = int(100 * vram / size)
                out.append(_c("AI on graphics card", pct >= 80, f"{pct}% of the model is on the GPU" if pct >= 80 else
                              f"only {pct}% on the GPU - replies will be slow. Update NVIDIA drivers and Ollama (new cards need the newest), or pick a smaller model", ""))
        except Exception:  # noqa: BLE001
            pass
    # --- data folder writable
    try:
        t = paths.file(".write_test")
        t.write_text("x", encoding="utf-8")
        t.unlink()
        out.append(_c("Data folder", True, str(paths.home())))
    except OSError as e:
        out.append(_c("Data folder", False, f"can't write to {paths.home()} ({e})", ""))
    return out
