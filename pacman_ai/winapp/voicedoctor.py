"""Voice doctor: "I can't hear you" / "you're too quiet" - finds out WHY and fixes what it safely can.
Looks at the voice engine in use, whether Windows has the speakers muted or turned way down, which speaker Pakman is sending to,
and whether the microphone is delivering a usable level. Then it says a test sentence out loud.
Pure helpers take plain values so they are tested without Windows."""
from __future__ import annotations

import os


def judge(engine: str, muted: bool | None, volume: int | None, outputs: list, chosen: str, mic_peak: int | None, piper_ok: bool,
          mic_block: str = "") -> tuple[list[str], list[str]]:
    """(problems found, fixes to apply) from plain facts. mic_block = Windows' privacy switch reason, if it blocks the mic."""
    problems, fixes = [], []
    if mic_block:
        problems.append("Windows is blocking the microphone: " + mic_block + " I can't change that switch for you.")
    if muted:
        problems.append("Windows has your speakers muted.")
        fixes.append("unmute")
    if volume is not None and volume < 25 and not muted:
        problems.append(f"The Windows master volume is only {volume}%.")
        fixes.append("volume")
    if engine == "none":
        problems.append("There is no voice engine at all.")
    elif engine == "sapi" and not piper_ok:
        problems.append("The nicer bundled voice (Piper) isn't available, so I'm using the plain Windows voice.")
    if chosen not in ("", "auto") and outputs and not any(chosen.lower() in str(o.get("name", "")).lower() for o in outputs):
        problems.append(f"Your chosen speaker '{chosen}' isn't connected any more.")
        fixes.append("auto_output")
    if outputs is not None and not outputs:
        problems.append("Windows reports no speakers or headphones at all.")
    if mic_peak is not None and mic_peak < 400:
        problems.append("Your microphone is very quiet. I now raise it automatically, but turning up the microphone in Windows Sound settings helps most.")
    return problems, fixes


def last_play() -> dict | None:
    """What the speaker helper reported last time it played something (device, seconds, loudness)."""
    try:
        import json
        from .. import paths
        return json.loads(paths.file("last_play.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def diagnose_and_fix(app, speak: bool = True) -> str:
    cfg, v = app.cfg, app.voice
    facts = {"engine": "unknown", "muted": None, "volume": None, "outputs": [], "chosen": str(cfg.get("audio.output_device", "auto") or "auto"), "mic_peak": None, "piper_ok": False, "mic_block": ""}
    try:
        if v is None:
            from ..interface.voice import Voice
            v = Voice(cfg, lambda *_: None)
        facts["engine"] = v.engine()
        facts["piper_ok"] = bool(v.piper_model() and v._piper_bin())
    except Exception:  # noqa: BLE001
        pass
    if os.name == "nt":
        from .consent import mic_block
        facts["mic_block"] = mic_block()
        try:
            from . import control_win
            facts["volume"] = control_win.get_volume()
            facts["muted"] = control_win.is_muted()
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import audio
            d = audio.list_devices()
            facts["outputs"] = d.get("outputs", [])
        except Exception:  # noqa: BLE001
            facts["outputs"] = None
        try:
            import json
            from .. import paths
            facts["mic_peak"] = int(json.loads(paths.file("mic_level.json").read_text(encoding="utf-8")).get("peak", 0)) or None
        except Exception:  # noqa: BLE001
            pass
    problems, fixes = judge(facts["engine"], facts["muted"], facts["volume"], facts["outputs"], facts["chosen"], facts["mic_peak"], facts["piper_ok"],
                            facts["mic_block"])
    done = []
    if os.name == "nt":
        from . import control_win
        if "unmute" in fixes:
            try:
                control_win.set_mute(False)
                done.append("unmuted the speakers")
            except Exception:  # noqa: BLE001
                pass
        if "volume" in fixes:
            try:
                control_win.set_volume(60)
                done.append("set the Windows volume to 60%")
            except Exception:  # noqa: BLE001
                pass
    if "auto_output" in fixes:
        cfg.set("audio.output_device", "auto")
        done.append("switched back to your default speakers")
    if float(cfg.get("voice.volume", 1.0) or 1.0) < 0.8:
        cfg.set("voice.volume", 1.0)
        done.append("set my own voice to full volume")
    if speak and v is not None and facts["engine"] != "none":
        import threading
        threading.Thread(target=v._say_now, args=("Voice check. If you can hear this sentence, my speakers work.",), daemon=True).start()
    names = ", ".join(str(o.get("name")) for o in (facts["outputs"] or [])[:4]) or "none found"
    lines = [f"Voice engine: {facts['engine']}" + ("" if facts["engine"] != "sapi" else " (Windows voice)"),
             f"Speakers I can use: {names}; sending to: {facts['chosen']}"]
    if facts["volume"] is not None:
        lines.append(f"Windows volume: {facts['volume']}%")
    lp = last_play()
    if lp:
        if lp.get("bytes", 0) == 0:
            lines.append("Last time I tried to talk, my voice engine produced no sound at all - I now switch to the Windows voice when that happens.")
        else:
            lines.append(f"Last time I talked I sent {lp.get('seconds', 0)} seconds of sound to {lp.get('device') or 'your default speaker'}"
                         + (" (it was nearly silent)." if lp.get("peak", 0) < 300 else "."))
    lines += (["What I found:"] + [f"- {p}" for p in problems]) if problems else ["I found nothing wrong with the speakers or settings."]
    if done:
        lines.append("What I fixed: " + "; ".join(done) + ".")
    lines.append("I just said a test sentence. If you still hear nothing, check that Windows is sending sound to the right speakers (Settings > System > Sound > Output).")
    return "\n".join(lines)
