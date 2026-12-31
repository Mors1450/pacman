"""Self-test: ACTIVELY tries each ability on this machine and tells you exactly what is broken and how to fix it.
(`doctor` only checks that programs exist; this checks that they work.)  Also: crash logging and a one-file bug report."""
from __future__ import annotations

import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from . import __version__, paths
from .util import redact

OK, WARN, FAIL = "ok", "warn", "fail"


def _run(argv, timeout=8):
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


def check(name: str, fn):
    """Run one check; it can never raise. fn returns (status, detail, fix)."""
    t0 = time.time()
    try:
        status, detail, fix = fn()
    except subprocess.TimeoutExpired:
        status, detail, fix = FAIL, "timed out", "the component is hanging - check it manually"
    except Exception as e:  # noqa: BLE001
        status, detail, fix = FAIL, f"{type(e).__name__}: {e}", "send this line to the developer (pacman-ai bugreport)"
    return {"name": name, "status": status, "detail": str(detail)[:300], "fix": fix, "secs": round(time.time() - t0, 2)}


def run(app, say=print, hardware: bool = True) -> list[dict]:
    R = []

    def add(name, fn):
        r = check(name, fn)
        R.append(r)
        say(r)

    # ---- core
    add("python", lambda: (OK, platform.python_version(), "") if sys.version_info >= (3, 10) else (FAIL, platform.python_version(), "install Python 3.10+"))

    def sqlite():
        import sqlite3
        c = sqlite3.connect(":memory:")
        c.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        integrity = app.db.one("PRAGMA integrity_check")
        return (OK, "database healthy, full-text search available", "") if list(integrity.values())[0] == "ok" else (FAIL, str(integrity), "restore from a backup: pacman-ai backup list")
    add("database", sqlite)

    def audit():
        ok, n, msg = app.audit.verify()
        return (OK, f"{n} entries intact", "") if ok else (FAIL, msg, "the audit log was modified - investigate, then back it up and start fresh")
    add("audit trail", audit)

    def home_perms():
        # Windows: POSIX mode bits mean nothing there. The folder lives under %LOCALAPPDATA% / the user profile, whose ACL
        # already limits it to this user, SYSTEM and Administrators. Report where it is rather than give Linux advice.
        if os.name == "nt":
            p = str(paths.home())
            prof = os.environ.get("USERPROFILE", "")
            inside = bool(prof) and os.path.normcase(p).startswith(os.path.normcase(prof))
            return (OK, f"inside your user profile ({p})", "") if inside else (
                WARN, f"outside your user profile ({p})", "keep Pakman's data under your user profile so other accounts can't read it")
        mode = paths.home().stat().st_mode & 0o777
        return (OK, oct(mode), "") if mode & 0o077 == 0 else (WARN, f"{oct(mode)} (others can read your Pakman folder)", "make the Pakman folder private to your account")
    add("private data folder", home_perms)

    def space():
        free = shutil.disk_usage(paths.home()).free
        return (OK if free > 2e9 else WARN, f"{free / 1e9:.1f} GB free", "free some disk space: ask Pakman 'what can I clean up'")
    add("disk space", space)

    def sandbox():
        r = app.sandbox.run_code("python", "print(6*7)", timeout=10)
        if "42" not in r.stdout:
            return FAIL, f"sandbox ({app.sandbox.mode}) did not run code: {r.stderr[:100]}", "reinstall Pakman"
        return WARN, "runs code in a Windows job (memory/process caps, no clipboard/desktop access); no file/network isolation yet, so running code always asks first", ""
    add("sandbox", sandbox)

    def vault():
        return (OK, "unlocked", "") if not app.vault.locked else (WARN if app.vault.exists() else WARN,
                "locked" if app.vault.exists() else "not created", "pacman-ai setup  (needed to store API keys, calendar links, mail password)")
    add("vault", vault)

    # ---- brain
    def brain():
        label = app.router.active_label()
        if label == "offline":
            return WARN, "no AI model reachable - offline command mode only", "pacman-ai brain   (install Ollama + pick a model)"
        t0 = time.time()
        comp = app.router.complete([{"role": "user", "content": 'Reply with exactly {"final": "ready"}'}], "You output JSON only.", hint="simple",
                                   max_tokens=40, json_mode=True)
        from .core.orchestrator import extract_json
        ok = (extract_json(comp.text) or {}).get("final") == "ready"
        secs = time.time() - t0
        detail = f"{comp.backend} answered in {secs:.1f}s" + ("" if ok else " but did NOT follow the JSON format")
        if not ok:
            return WARN, detail, "this model is too weak to drive Pakman - try a bigger one: pacman-ai brain"
        return (WARN if secs > 25 else OK), detail, ("model is slow: use a smaller model or free RAM" if secs > 25 else "")
    add("AI brain (live test)", brain)

    # ---- network
    def net():
        from .computer import web
        try:
            final, status, _, raw = web.fetch("https://example.com", timeout=10)
        except web.WebError as e:
            return WARN, f"could not reach the internet: {str(e)[:120]}", "check your connection; behind a proxy/VPN that resolves to private addresses Pakman's web safety check blocks it"
        return (OK, f"HTTPS works (HTTP {status})", "") if status == 200 and "Example" in raw else (WARN, f"HTTP {status}", "check your connection / proxy")
    add("internet", net)

    # ---- hardware (Windows audio devices + voice engines; the full real-hardware run is `Pakman.exe --selftest`)
    if hardware:
        def audio_devices():
            from .winapp import audio as wa
            d = wa.list_devices() or {}
            ins, outs = d.get("inputs") or [], d.get("outputs") or []
            if not ins and not outs:
                return WARN, "Windows reported no audio devices to Pakman", "Settings > System > Sound; then Pakman's Voice page > Test"
            return (OK if ins and outs else WARN), f"{len(ins)} microphone(s), {len(outs)} speaker(s)", "" if ins and outs else "plug in / enable the missing device in Windows Sound settings"
        add("microphones & speakers", audio_devices)

        def speakers():
            from .interface.voice import Voice
            eng = Voice(app.cfg, lambda t: None).engine()
            if eng == "none":
                return FAIL, "no text-to-speech engine", "reinstall Pakman (the installer ships the Piper voice); Windows SAPI is the fallback"
            return (OK if eng == "piper" else WARN), f"voice engine: {eng}", "" if eng == "piper" else "the natural Piper voice isn't loading: Voice page > Test voice"
        add("voice output", speakers)

        def stt():
            from .interface.voice import Voice
            ok, why = Voice(app.cfg, lambda t: None).check()
            return (OK, "speech recognition ready", "") if ok else (WARN, why, "Voice page > Test microphone")
        add("speech recognition", stt)

    def autostart():
        from .winapp import platform as _P
        if _P.autostart_enabled():
            return OK, "Pakman starts when you sign in to Windows", ""
        return WARN, "Pakman doesn't start by itself yet (optional)", "Settings > Start with Windows"
    add("autostart", autostart)

    def notes_engine():
        from .computer.transcribe import TranscribeError
        try:
            eng = app.lectures.transcriber.pick()
        except TranscribeError as e:
            return WARN, "no offline speech-to-text engine (needed for lecture notes)", str(e).split("[")[0].strip()[:200]
        return OK, f"lecture notes will use {eng.name}", ""
    add("lecture transcription", notes_engine)

    def voiceprint():
        mode = str(app.cfg.get("voice.speaker_mode", "off")).lower()
        from .security.voiceprint import VoicePrint
        enrolled = VoicePrint().enrolled()
        if mode in ("soft", "strict") and not enrolled:
            return WARN, f"speaker check is '{mode}' but no voiceprint exists, so it does nothing", "pacman-ai voice-enroll"
        return OK, "only-my-voice is " + (mode if mode in ("soft", "strict") else "off (optional: pacman-ai voice-enroll)"), ""
    add("speaker check", voiceprint)

    def vision_model():
        ob = app.router.backends.get("ollama")
        try:
            models = ob._models() if ob else []
        except Exception:  # noqa: BLE001
            models = []
        vis = [m for m in models if any(h in m.lower() for h in ("llava", "moondream", "vision", "minicpm-v", "bakllava", "qwen2-vl", "qwen2.5vl", "gemma3", "llama3.2-vision"))]
        if vis:
            return OK, f"a local vision model is installed ({vis[0]}): 'explain this', object recognition", ""
        return WARN, "no local vision model: screen/object questions fall back to text-only or rules", "ollama pull llava   (or moondream for a small one)"
    add("vision model", vision_model)

    def activity_state():
        st = app.activity.status().splitlines()[0] if app.activity.status() else ""
        return OK, st or "activity tracking is off (opt-in: 'turn on activity tracking')", ""
    add("activity tracking", activity_state)

    def object_memory():
        n = app.db.one("SELECT COUNT(*) n FROM objects")["n"]
        try:
            import PIL  # noqa: F401
        except ImportError:
            return WARN, "object memory needs Pillow (missing from this build)", "reinstall Pakman"
        return OK, f"object memory ready ({n} taught object{'s' if n != 1 else ''}; faces are never recognised)", ""
    add("object memory", object_memory)

    def speech_engine():
        eng = str(app.cfg.get("voice.stt_engine", "auto")).lower()
        if eng == "vosk":
            return OK, "requests are heard by Vosk only (Whisper re-hearing is switched off)", ""
        from .interface.stt import WhisperEars
        e = WhisperEars(app.cfg)
        if e.available():
            return OK, "requests are re-heard by Whisper (accurate, offline)", ""
        return (WARN if eng == "whisper" else OK), f"requests are heard by Vosk ({e.error or 'Whisper not available'})", ""
    add("speech engine", speech_engine)

    def selftrain_state():
        rows = app.selftrain.readiness()
        miss = [w for ok, w, _ in rows if not ok]
        if app.selftrain.enabled() and miss:
            return WARN, "self-training is on but not ready: " + "; ".join(miss[:3]), "say 'self training status' for the fixes"
        return OK, "self-training is " + ("on and ready" if app.selftrain.enabled() else f"off (light learning still runs; real training needs: {', '.join(miss[:2]) or 'nothing'})"), ""
    add("self-training", selftrain_state)

    def vault_unlock():
        from . import paths as _p
        from .ext import keyring as _kr
        if not _p.file("vault.enc").exists():
            return OK, "no vault (optional: pacman-ai setup creates one)", ""
        if _kr.fetch() is not None:
            return OK, "the vault unlocks by itself on this PC (Windows DPAPI)", ""
        return WARN, "the vault starts locked each time (saved API keys can't be used until you unlock it)", "Settings > Vault: unlock with 'Remember on this PC' ticked"
    add("vault unlock", vault_unlock)

    def integrity():
        r = app.securitypass.integrity.check()
        if r["status"] == "ok":
            return OK, "Pakman's files match the saved fingerprint", ""
        if r["status"] == "no_baseline":
            return WARN, "no fingerprint of Pakman's files yet", "pacman-ai security --baseline"
        return FAIL, f"{len(r['modified'])} files changed, {len(r['added'])} added, {len(r['removed'])} removed since the fingerprint", \
            "if you didn't update Pakman: pacman-ai update --rollback; if you did: pacman-ai security --baseline"
    add("file integrity", integrity)

    return R


def render(results: list[dict]) -> str:
    sym = {OK: "✔", WARN: "!", FAIL: "✘"}
    lines = []
    for r in results:
        lines.append(f"  {sym[r['status']]} {r['name']:30} {r['detail']}")
        if r["status"] != OK and r["fix"]:
            lines.append(f"      fix: {r['fix']}")
    bad, warn = sum(r["status"] == FAIL for r in results), sum(r["status"] == WARN for r in results)
    lines.append(f"\n  {len(results) - bad - warn} working, {warn} could be better, {bad} broken.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- crash log + bug report
def crash_log() -> Path:
    return paths.file("crash.log")


CRASH_LOG_MAX = 1_000_000                                   # bytes; the older half is kept as crash.log.1


def log_crash(exc_type, exc, tb, where: str = "main") -> None:
    try:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        p = crash_log()
        try:
            if p.stat().st_size > CRASH_LOG_MAX:                # a crash loop can't fill the disk
                os.replace(p, p.with_name(p.name + ".1"))
        except OSError:
            pass
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} ({where}) v{__version__} ===\n{redact(text)}")
    except Exception:
        pass


def install_crash_handlers() -> None:
    prev = sys.excepthook

    def hook(t, e, tb):
        if not issubclass(t, KeyboardInterrupt):
            log_crash(t, e, tb, "main")
        prev(t, e, tb)
    sys.excepthook = hook
    threading.excepthook = lambda a: log_crash(a.exc_type, a.exc_value, a.exc_traceback, f"thread {getattr(a.thread, 'name', '?')}")


def bugreport(app, out: str | None = None) -> str:
    """A single redacted text file with everything needed to diagnose a problem. Contains no passwords/keys."""
    lines = [f"Pakman v{__version__} bug report  {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"OS: {platform.platform()}  Python {platform.python_version()}  session: {os.environ.get('SESSIONNAME', '?')}",
             f"Brain: {app.router.active_label()}  sandbox: {app.sandbox.mode}  tools: {len(app.registry.names())}", "", "== self-test =="]
    lines.append(render(run(app, say=lambda r: None)))
    lines += ["", "== recent crashes =="]
    try:
        lines.append(crash_log().read_text(encoding="utf-8")[-3000:] or "(none)")
    except OSError:
        lines.append("(none)")
    lines += ["", "== last audit entries =="]
    try:
        for e in app.audit.tail(25):
            lines.append(f"{e['kind']}: {str(e['data'])[:160]}")
    except Exception:
        lines.append("(unavailable)")
    lines += ["", "== recent mistakes =="]
    try:
        lines.append(app.mistakes.report()[:1500])
    except Exception:
        lines.append("(unavailable)")
    text = redact("\n".join(lines))
    path = Path(out).expanduser() if out else paths.file("bugreport.txt")
    path.write_text(text, encoding="utf-8")
    return str(path)
