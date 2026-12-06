"""One-click diagnostics: everything needed to see why voice, mic or the AI isn't working, with secrets removed. Saved to a file and shown on screen."""
from __future__ import annotations

import json
import platform
import time

from .. import __version__, paths
from ..util import redact

CFG_KEYS = ("audio.input_device", "audio.output_device", "voice.enabled", "voice.engine", "voice.stt_engine", "voice.wake_words", "voice.speak_replies",
            "voice.speed", "voice.echo_cancel", "voice.auto_gain", "voice.speech_peak", "voice.vad_sensitivity", "voice.barge_in", "brain.backend",
            "brain.ollama_model", "security.autonomy", "app.hotkey")


def _tail(path, n=40) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []


def build(app, gui=None) -> str:
    out = [f"PAKMAN DIAGNOSTICS  {time.strftime('%Y-%m-%d %H:%M:%S')}", f"version {__version__}  |  {platform.platform()}  |  python {platform.python_version()}", ""]
    out.append("SETTINGS")
    for k in CFG_KEYS:
        try:
            out.append(f"  {k} = {app.cfg.get(k)}")
        except Exception:  # noqa: BLE001
            pass
    if gui is not None:
        try:
            v = gui.voice_status()
            out += ["", "VOICE", "  " + json.dumps({k: v.get(k) for k in ("enabled", "running", "listening", "engine", "speaking", "last_error", "problems", "mic", "heard")}, default=str)[:900]]
        except Exception as e:  # noqa: BLE001
            out += ["", f"VOICE (could not read: {e})"]
        try:
            d = gui.devices()
            out += ["", "AUDIO DEVICES", "  inputs: " + ", ".join(f"{x['name']}{' [default]' if x.get('default') else ''}{' [virtual]' if x.get('virtual') else ''}" for x in d.get("inputs", [])),
                    "  outputs: " + ", ".join(f"{x['name']}{' [default]' if x.get('default') else ''}" for x in d.get("outputs", []))]
        except Exception as e:  # noqa: BLE001
            out += ["", f"AUDIO DEVICES (could not read: {e})"]
        try:
            out += ["", "HEALTH"] + [f"  [{'ok' if c.get('ok') else 'PROBLEM'}] {c.get('name')}: {c.get('detail')}" for c in gui.health()]
        except Exception as e:  # noqa: BLE001
            out += ["", f"HEALTH (could not read: {e})"]
    out += ["", "AUDIO HELPER LOG (last lines)"] + ["  " + l for l in _tail(paths.file("audio_error.log"), 25)]
    out += ["", "VOICE ENGINE (PIPER) LOG (last lines)"] + ["  " + l for l in _tail(paths.file("piper_error.log"), 15)]
    out += ["", "LAST SOUND PLAYED"] + ["  " + l for l in _tail(paths.file("last_play.json"), 3)]
    out += ["", "CRASHES (last lines)"] + ["  " + redact(l) for l in _tail(paths.file("crash.log"), 40)]
    try:
        v = getattr(app, "voice", None)
        if v is not None:
            e = v.ears() if hasattr(v, "ears") else None
            why = "" if e else (getattr(getattr(v, "_ears", None), "error", "") or "")
            out += ["", "EARS", "  whisper: " + (f"on ({e.device or 'loading'})" if e else "off" + (f" - {why}" if why else "")),
                    f"  mic restarts: {getattr(v, 'restarts', 0)}  whisper fixes: {v.stats.get('whisper_fixed', 0)}  piper failures: {getattr(v, 'piper_failures', 0)}",
                    f"  last voice error: {getattr(v, 'last_error', '')}"]
    except Exception:  # noqa: BLE001
        pass
    try:
        out += ["", "RECENT ACTIVITY"] + ["  " + redact(json.dumps({k: v for k, v in e.items() if k not in ("hash", "prev")}, default=str))[:220] for e in app.audit.tail(30)]
    except Exception:  # noqa: BLE001
        pass
    text = redact("\n".join(out))
    try:
        (paths.home() / "diagnostics.txt").write_text(text, encoding="utf-8")
    except OSError:
        pass
    return text
