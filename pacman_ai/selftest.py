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
        mode = paths.home().stat().st_mode & 0o777
        return (OK, oct(mode), "") if mode & 0o077 == 0 else (WARN, f"{oct(mode)} (others can read your PacMan folder)", f"chmod 700 {paths.home()}")
    add("private data folder", home_perms)

    def space():
        free = shutil.disk_usage(paths.home()).free
        return (OK if free > 2e9 else WARN, f"{free / 1e9:.1f} GB free", "free some disk space: ask PacMan 'what can I clean up'")
    add("disk space", space)

    def sandbox():
        r = app.sandbox.run_code("python", "print(6*7)", timeout=10)
        weak = app.sandbox.mode in ("unshare", "rlimit")
        if "42" not in r.stdout:
            return FAIL, f"sandbox ({app.sandbox.mode}) did not run code: {r.stderr[:100]}", "sudo apt install bubblewrap"
        return (WARN if weak else OK), f"works ({app.sandbox.mode})", ("sudo apt install bubblewrap  (stronger isolation)" if weak else "")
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
            return WARN, detail, "this model is too weak to drive PacMan - try a bigger one: pacman-ai brain"
        return (WARN if secs > 25 else OK), detail, ("model is slow: use a smaller model or free RAM" if secs > 25 else "")
    add("AI brain (live test)", brain)

    # ---- network
    def net():
        from .computer import web
        try:
            final, status, _, raw = web.fetch("https://example.com", timeout=10)
        except web.WebError as e:
            return WARN, f"could not reach the internet: {str(e)[:120]}", "check your connection; behind a proxy/VPN that resolves to private addresses PacMan's web safety check blocks it"
        return (OK, f"HTTPS works (HTTP {status})", "") if status == 200 and "Example" in raw else (WARN, f"HTTP {status}", "check your connection / proxy")
    add("internet", net)

    # ---- hardware / desktop (needs a real PC session)
    if hardware:
        session = os.environ.get("XDG_SESSION_TYPE", "").lower() or ("wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11" if os.environ.get("DISPLAY") else "none")
        add("desktop session", lambda: (OK if session == "x11" else WARN, session, "mouse/keyboard control needs X11: log out and pick 'Xorg' on the login screen") if session != "none"
            else (WARN, "no graphical session detected", "run PacMan from inside your desktop for screen/mouse features"))

        def xdo():
            from .computer import mouse
            w, h = mouse.screen_size()
            return OK, f"screen {w}x{h}, {mouse.position()}", ""
        add("mouse & keyboard (xdotool)", xdo)

        def shot():
            from .computer import screenshot
            p = screenshot.capture()
            head = open(p, "rb").read(24)
            if head[:8] != b"\x89PNG\r\n\x1a\n":
                return FAIL, "screenshot is not a valid PNG", "sudo apt install scrot"
            w, h = struct.unpack(">II", head[16:24])
            return OK, f"{w}x{h} captured", ""
        add("screenshots", shot)

        def clip():
            from .computer import clipboard
            tag = f"pacman-selftest-{int(time.time())}"
            old = None
            try:
                old = clipboard.get()
            except Exception:
                pass
            clipboard.set(tag)
            got = clipboard.get().strip()
            if old is not None:
                clipboard.set(old)
            return (OK, "read/write works", "") if got == tag else (FAIL, "clipboard did not round-trip", "sudo apt install xclip")
        add("clipboard", clip)

        def speakers():
            from .interface.voice import Voice
            v = Voice(app.cfg, lambda t: None)
            eng = v.engine()
            if eng == "none":
                return FAIL, "no text-to-speech engine", "sudo apt install espeak-ng   (or: pacman-ai voice-setup)"
            if not (shutil.which("aplay") or shutil.which("paplay")):
                return WARN, f"engine {eng} but no audio player", "sudo apt install alsa-utils"
            return (OK if eng == "piper" else WARN), f"voice engine: {eng}", ("" if eng == "piper" else "pacman-ai voice-setup  (natural voice)")
        add("voice output", speakers)

        def mic():
            rec = shutil.which("arecord")
            if not rec:
                return FAIL, "arecord missing", "sudo apt install alsa-utils"
            with tempfile.TemporaryDirectory() as td:
                f = Path(td) / "t.raw"
                r = subprocess.run(["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw", "-d", "1", str(f)], capture_output=True, text=True, timeout=8)
                if r.returncode or not f.exists() or f.stat().st_size < 8000:
                    return FAIL, (r.stderr.strip()[:120] or "no audio captured"), "check your microphone is plugged in and not muted (alsamixer / pavucontrol)"
                data = f.read_bytes()
            samples = struct.unpack("<" + "h" * (len(data) // 2), data[: len(data) // 2 * 2])
            peak = max(abs(s) for s in samples)
            return (OK, f"recording works (level {peak})", "") if peak > 30 else (WARN, "recording works but it is silent", "unmute the microphone / raise input volume")
        add("microphone", mic)

        def stt():
            from .interface.voice import Voice
            ok, why = Voice(app.cfg, lambda t: None).check()
            return (OK, "speech recognition ready", "") if ok else (WARN, why, "pacman-ai voice-setup")
        add("speech recognition", stt)

        def camera():
            import glob
            return (OK, ", ".join(glob.glob("/dev/video*")), "") if glob.glob("/dev/video*") else (WARN, "no webcam found (optional)", "")
        add("webcam", camera)

        def pw():
            try:
                import playwright  # noqa: F401
            except ImportError:
                return WARN, "playwright not installed (needed for logged-in school pages)", "pip install --user --break-system-packages playwright && playwright install chromium"
            return OK, "installed", ""
        add("browser automation", pw)

        def ocr():
            return (OK, "tesseract found", "") if shutil.which("tesseract") else (WARN, "no OCR", "sudo apt install tesseract-ocr")
        add("OCR (reading screens/images)", ocr)

    def autostart():
        from .dev import service
        st = service.status()
        if st["active"] == "no systemd":
            return WARN, "systemd isn't available", "start it yourself with: pacman-ai daemon"
        if st["active"] == "active":
            return OK, "background service is running (starts at login, restarts if it crashes)", ""
        return WARN, "PacMan doesn't start by itself yet", "pacman-ai service install"
    add("autostart", autostart)

    def notes_engine():
        from .computer.transcribe import TranscribeError
        try:
            eng = app.lectures.transcriber.pick()
        except TranscribeError as e:
            return WARN, "no offline speech-to-text engine (needed for lecture notes)", str(e).split("[")[0].strip()[:200]
        return OK, f"lecture notes will use {eng.name}", ""
    add("lecture transcription", notes_engine)

    def lecture_mic():
        if shutil.which("arecord") or shutil.which("parecord"):
            return OK, "a recorder is installed", ""
        return WARN, "can't record audio (lectures, voice enrolment)", "sudo apt install alsa-utils"
    add("audio recorder", lecture_mic)

    def terminal_hook():
        from .computer import termwatch as tw
        sh = tw.detect_shell()
        rc = tw.rc_file(sh)
        try:
            installed = tw.MARK in rc.read_text(errors="replace", encoding="utf-8") or (sh == "fish" and rc.exists())
        except OSError:
            installed = False
        if installed:
            return OK, f"terminal watcher hook is in your {sh} startup file", ""
        return WARN, "PacMan can't see failed terminal commands yet (optional)", "pacman-ai shell-hook --install"
    add("terminal watcher", terminal_hook)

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

    def screen_extras():
        import shutil as _sh
        missing = [n for n, why in (("zbarimg", "barcodes/QR: sudo apt install zbar-tools"), ("xprintidle", "idle detection: sudo apt install xprintidle"),
                                    ("xdotool", "window titles: sudo apt install xdotool")) if not _sh.which(n)]
        if not missing:
            return OK, "barcode reader, idle detector and window-title tools are installed", ""
        return WARN, "optional screen helpers missing: " + ", ".join(missing), "sudo apt install zbar-tools xprintidle xdotool"
    add("screen helpers", screen_extras)

    def activity_state():
        st = app.activity.status().splitlines()[0] if app.activity.status() else ""
        return OK, st or "activity tracking is off (opt-in: 'turn on activity tracking')", ""
    add("activity tracking", activity_state)

    def object_memory():
        n = app.db.one("SELECT COUNT(*) n FROM objects")["n"]
        try:
            import PIL  # noqa: F401
        except ImportError:
            return WARN, "object memory needs Pillow", "sudo apt install python3-pil"
        return OK, f"object memory ready ({n} taught object{'s' if n != 1 else ''}; faces are never recognised)", ""
    add("object memory", object_memory)

    def speech_engine():
        eng = str(app.cfg.get("voice.stt_engine", "vosk")).lower()
        if eng == "whisper":
            from .computer.transcribe import Transcriber
            ready = [e.name for e in Transcriber(app.cfg).engines() if e.name != "vosk" and e.available()[0]]
            return (OK, f"push-to-talk uses {ready[0]}", "") if ready else (WARN, "voice.stt_engine is whisper but no Whisper engine is installed (falls back to Vosk)",
                                                                          "pip install --user --break-system-packages faster-whisper")
        return OK, "push-to-talk uses Vosk (for better accuracy: pip install faster-whisper, then config set voice.stt_engine whisper)", ""
    add("speech engine", speech_engine)

    def selftrain_state():
        rows = app.selftrain.readiness()
        miss = [w for ok, w, _ in rows if not ok]
        if app.selftrain.enabled() and miss:
            return WARN, "self-training is on but not ready: " + "; ".join(miss[:3]), "say 'self training status' for the fixes"
        return OK, "self-training is " + ("on and ready" if app.selftrain.enabled() else f"off (light learning still runs; real training needs: {', '.join(miss[:2]) or 'nothing'})"), ""
    add("self-training", selftrain_state)

    def face_ready():
        from .interface import jarvis
        probs = jarvis.preflight(app, jarvis.find_browser(str(app.cfg.get("face.browser", "") or "")), jarvis.have_display(), False)
        blockers = [p for p in probs if p.blocking]
        if blockers:
            return FAIL, "the hands-free full-screen mode can't work yet: " + blockers[0].what, blockers[0].fix
        tips = [p for p in probs if not p.blocking]
        if tips:
            return WARN, "full-screen mode will run, but: " + tips[0].what, tips[0].fix
        return OK, "full-screen hands-free mode is ready (pacman-ai jarvis)", ""
    add("full-screen mode", face_ready)

    def vault_unlock():
        from . import paths as _p
        from .ext import keyring as _kr
        if not _p.file("vault.enc").exists():
            return OK, "no vault (optional: pacman-ai setup creates one)", ""
        if _kr.fetch() is not None:
            return OK, "the vault unlocks by itself at login (desktop keyring)", ""
        if not _kr.available():
            return WARN, "the vault stays locked in full-screen mode (nobody can type the password)", "sudo apt install libsecret-tools, then: pacman-ai vault-remember"
        return WARN, "the vault stays locked in full-screen mode (nobody can type the password)", "pacman-ai vault-remember"
    add("vault unlock", vault_unlock)

    def integrity():
        r = app.securitypass.integrity.check()
        if r["status"] == "ok":
            return OK, "PacMan's files match the saved fingerprint", ""
        if r["status"] == "no_baseline":
            return WARN, "no fingerprint of PacMan's files yet", "pacman-ai security --baseline"
        return FAIL, f"{len(r['modified'])} files changed, {len(r['added'])} added, {len(r['removed'])} removed since the fingerprint", \
            "if you didn't update PacMan: pacman-ai update --rollback; if you did: pacman-ai security --baseline"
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


def log_crash(exc_type, exc, tb, where: str = "main") -> None:
    try:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        with open(crash_log(), "a", encoding="utf-8") as f:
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
    lines = [f"PacMan v{__version__} bug report  {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"OS: {platform.platform()}  Python {platform.python_version()}  session: {os.environ.get('XDG_SESSION_TYPE', '?')}",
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
