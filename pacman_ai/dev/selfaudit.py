"""Self-audit: Pakman looks at itself and tells you, in priority order, what is weak. READ-ONLY - it changes nothing.

It combines what already exists (the security code scan, how fast it has been answering, whether its model fits your hardware, what
recently failed, which helper programs are missing) into one ranked list with a concrete next step for each. Fixing is a separate,
approved step through the existing self-improvement pipeline (staged copy -> tests -> your approval -> snapshot -> rollback)."""
from __future__ import annotations

import shutil
from pathlib import Path

HELPERS = (("playerctl", "music/media control", "sudo apt install playerctl"), ("mpv", "playing audio from a search", "sudo apt install mpv"),
           ("yt-dlp", "finding YouTube videos/songs", "sudo apt install yt-dlp"), ("xdotool", "keyboard/mouse control", "sudo apt install xdotool"),
           ("wmctrl", "window control", "sudo apt install wmctrl"), ("xprintidle", "knowing when you are at your desk (break reminders, wake-word-free listening)", "sudo apt install xprintidle"), ("tesseract", "reading text on screen", "sudo apt install tesseract-ocr"),
           ("notify-send", "desktop notifications", "sudo apt install libnotify-bin"), ("secret-tool", "unlocking the vault without typing",
                                                                                          "sudo apt install libsecret-tools"))


class Finding:
    def __init__(self, sev: int, area: str, what: str, fix: str):
        self.sev, self.area, self.what, self.fix = sev, area, what, fix      # sev: 3 high, 2 medium, 1 low


def audit(app, which=shutil.which) -> list[Finding]:
    out: list[Finding] = []
    # 1. security scan of Pakman's own code
    try:
        from ..security.hardening import CodeScan
        import tempfile
        found, _hidden = CodeScan(store=Path(tempfile.mkdtemp()) / "scan.json").scan("medium")
        for f in found[:5]:
            out.append(Finding(3 if f.get("severity") == "high" else 2, "security", f"{f.get('file', '?')}:{f.get('line', '?')} {f.get('message', '')}", "review it, then fix or accept it"))
    except Exception as e:  # noqa: BLE001
        out.append(Finding(1, "audit", f"code scan couldn't run ({e})", "run `pacman-ai doctor`"))
    # 2. audit trail intact?
    try:
        ok = app.audit.verify()
        ok = ok[0] if isinstance(ok, tuple) else ok
        if ok is False:
            out.append(Finding(3, "security", "the audit log's hash chain is broken (something edited it)", "run `pacman-ai audit verify` and investigate"))
    except Exception:  # noqa: BLE001
        pass
    # 3. speed
    try:
        for tip in app.orchestrator.latency.advice():
            if "healthy" not in tip and "No requests" not in tip:
                out.append(Finding(2, "speed", tip, "run `pacman-ai speed`"))
    except Exception:  # noqa: BLE001
        pass
    # 4. model vs hardware
    try:
        from ..core import hardware
        hw = hardware.detect()
        model = app.cfg.get("brain.ollama_model")
        f = hardware.estimate(model, hw, int(app.cfg.get("brain.num_ctx", 8192)))
        if f.where == "no":
            out.append(Finding(3, "model", f"{model}: {f.note}", "run `pacman-ai hardware` for a model that fits"))
        elif f.speed == "slow":
            out.append(Finding(2, "model", f"{model}: {f.note}", "run `pacman-ai hardware` for a faster model"))
    except Exception:  # noqa: BLE001
        pass
    # 4b. a small model for plain chat makes simple answers several times quicker
    try:
        ob = app.router.backends.get("ollama")
        if ob is not None and ob.available() and app.cfg.get("brain.lean_prompt", True):
            if not ob._fast_model(ob._models(), ob._pick_main()) and not app.cfg.get("brain.fast_model"):
                from ..core import models as _m
                if _m.profile(ob._pick_main()).size_b > 4.0:
                    out.append(Finding(2, "speed", "no small fast model installed: plain chat is answered by the big model", "ollama pull llama3.2:3b (Pakman then uses it automatically for simple questions)"))
    except Exception:  # noqa: BLE001
        pass
    # 5. recent failures
    try:
        recent = [e for e in app.audit.tail(300) if e.get("kind") == "task_end" and (e.get("data") or {}).get("ok") is False]
        if len(recent) >= 5:
            out.append(Finding(2, "reliability", f"{len(recent)} of the last tasks failed", "ask 'what mistakes do I keep making' (mistakes.report)"))
        unv = [e for e in app.audit.tail(300) if e.get("kind") == "verify" and (e.get("data") or {}).get("ok") is False]
        if unv:
            out.append(Finding(2, "reliability", f"{len(unv)} actions could not be verified (said they worked, but didn't)", "check the audit log for kind=verify"))
    except Exception:  # noqa: BLE001
        pass
    # 6. missing helper programs
    for exe, why, fix in HELPERS:
        if not which(exe):
            out.append(Finding(1, "tools", f"{exe} is not installed (needed for {why})", fix))
    # 7. things not set up
    if not app.cfg.get("mail.smtp_host"):
        out.append(Finding(1, "setup", "email sending isn't set up (messages open a draft instead)", "set mail.smtp_host / mail.user and `vault set smtp_password`"))
    try:
        if not app.vault.get("spotify_client_id"):
            out.append(Finding(1, "setup", "Spotify hands-free play isn't set up (it opens search instead)", "`vault set spotify_client_id` and `spotify_client_secret` (free at developer.spotify.com)"))
    except Exception:  # noqa: BLE001
        pass
    out.sort(key=lambda f: -f.sev)
    return out


def text(app, which=shutil.which) -> str:
    fs = audit(app, which)
    if not fs:
        return "Self-audit: nothing found. (Checked: code security, audit log, speed, model vs hardware, recent failures, helper programs, setup.)"
    name = {3: "HIGH", 2: "MEDIUM", 1: "LOW"}
    lines = [f"Self-audit: {len(fs)} finding(s), most important first."]
    for i, f in enumerate(fs, 1):
        lines.append(f"{i}. [{name[f.sev]}] {f.area}: {f.what}\n     -> {f.fix}")
    return "\n".join(lines)
