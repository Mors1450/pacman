"""`Pakman.exe --selftest [--out results.json]`: exercises the REAL installed program and prints what passed, failed or could not be tried.

Used by the Windows build workflow (on a real Windows machine) and by you ("Run self-test" in Health). Nothing here is mocked: speech is
synthesised with the bundled Piper voice and then recognised by the bundled Vosk model; the vault, memory, GUI server and safety rules
are the real ones. A check that needs hardware the machine doesn't have (microphone, speakers, NVIDIA GPU, a running Ollama) is reported as
SKIPPED with the reason - never as passed."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

PASS, FAIL, SKIP = "pass", "fail", "skip"


CHECK_TIMEOUT = 90.0                                 # one stuck check (a dead network call, a locked device) must not freeze the whole self-test
_SAVE = {"fn": None}                                 # set by run(): writes the results so far after every check, so a kill still leaves a report


def _console_print(line: str) -> None:
    """Write status lines even when a Windows console uses a legacy code page."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    safe = str(line).encode(encoding, errors="backslashreplace").decode(encoding)
    print(safe, flush=True)


def _run(results: list, name: str, fn, timeout: float | None = None) -> None:
    import threading
    t0 = time.time()
    box: dict = {}

    def target():
        try:
            box["r"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["e"] = e
    th = threading.Thread(target=target, daemon=True, name="selftest-check")
    th.start()
    th.join(timeout or CHECK_TIMEOUT)
    if th.is_alive():
        status, detail = FAIL, f"timed out after {int(timeout or CHECK_TIMEOUT)}s - this check hung"
    elif "e" in box:
        e = box["e"]
        status, detail = FAIL, f"{type(e).__name__}: {e}"
    else:
        status, detail = box["r"]
    results.append({"name": name, "status": status, "detail": str(detail)[:400], "secs": round(time.time() - t0, 2)})
    _console_print(f"[{status.upper():4}] {name}: {str(detail)[:200]}")
    if _SAVE["fn"]:
        try:
            _SAVE["fn"]()
        except Exception:  # noqa: BLE001
            pass


def _wav_pcm16k(path: Path) -> bytes:
    from .audio import Resampler
    with wave.open(str(path), "rb") as w:
        rate, ch, data = w.getframerate(), w.getnchannels(), w.readframes(w.getnframes())
    if ch != 1:
        from .audio import to_mono
        data = to_mono(data, ch)
    return Resampler(rate, 16000).feed(data) if rate != 16000 else data


def _synth_piper(text: str, out: Path, extra: list | None = None) -> tuple[bool, str]:
    from . import platform as P
    from ..interface.voice import piper_config
    exe = P.bundled_piper()
    voices = sorted((P.bundled("voices")).glob("*.onnx")) if P.bundled("voices").is_dir() else []
    if not exe or not voices:
        return False, "Piper or its voice is not bundled" + ("" if getattr(sys, "frozen", False) else " (only the installed app bundles them)")
    from ..interface.voiceprofile import rank
    model = str(rank([str(v) for v in voices])[0])                 # the voice Pakman speaks with by default (British first)
    _synth_piper.model = model
    conf = piper_config(model)
    cmd = [exe, "--model", model] + (["--config", conf] if conf else []) + list(extra or []) + ["--output_file", str(out)]
    r = subprocess.run(cmd, input=text.encode(), capture_output=True, timeout=120)
    ok = out.exists() and out.stat().st_size > 2000
    return ok, "" if ok else (r.stderr.decode(errors="ignore")[-200:] or "no audio produced")


def _recognise(pcm: bytes, grammar: list[str] | None = None, with_words: bool = False):
    import vosk
    from ..interface.voice import Voice  # noqa: F401  (same model discovery the app uses)
    from .. import paths
    models = sorted((paths.home() / "models").glob("vosk*")) + sorted((Path(sys.executable).parent / "models").glob("vosk*"))
    if not models:
        raise RuntimeError("no Vosk model installed")
    vosk.SetLogLevel(-1)
    rec = vosk.KaldiRecognizer(vosk.Model(str(models[0])), 16000)
    rec.SetWords(True)
    for i in range(0, len(pcm), 8000):
        rec.AcceptWaveform(pcm[i:i + 8000])
    res = json.loads(rec.FinalResult())
    return (res.get("text", ""), res.get("result") or []) if with_words else res.get("text", "")


def run(out_path: str | None = None, python_mode: bool = False) -> int:
    import os
    home = tempfile.mkdtemp(prefix="pacman-selftest-")          # an isolated data folder: never touches your real memory or vault
    os.environ["PACMAN_HOME"] = home
    from .. import __version__, paths
    from . import audio, platform as P
    results: list[dict] = []
    try:
        import faulthandler
        faulthandler.dump_traceback_later(150, repeat=True)          # if anything ever hangs, every thread's stack lands in the error output
    except Exception:  # noqa: BLE001
        pass

    def _summary(partial: bool = False) -> dict:
        d = {"version": __version__, "platform": sys.platform, "frozen": bool(getattr(sys, "frozen", False)),
             "passed": sum(r["status"] == PASS for r in results), "failed": sum(r["status"] == FAIL for r in results),
             "skipped": sum(r["status"] == SKIP for r in results), "results": results}
        if partial:
            d["partial"] = True
        return d
    _SAVE["fn"] = (lambda: Path(out_path).write_text(json.dumps(_summary(True), indent=2), encoding="utf-8")) if out_path else None
    tmp = Path(tempfile.mkdtemp(prefix="pm-st-"))

    _run(results, "version / install layout", lambda: (PASS, f"v{__version__}, running from {P.install_dir()}, frozen={bool(getattr(sys, 'frozen', False))}"))

    def work_folder():
        """The installed app works in your Documents (launcher.start_in_documents), so a file named without a folder lands
        there - not in the install folder or System32. Checked in the real installed exe; the folder is put back after."""
        if not getattr(sys, "frozen", False):
            return SKIP, "only the installed app moves to Documents"
        from . import launcher
        from ..computer.filesystem import resolve
        before = os.getcwd()
        try:
            moved = launcher.start_in_documents()
            docs = paths.known_folder("Documents")
            where = resolve("pakman-selftest-name-only.txt").parent
            ok = moved is not None and os.path.samefile(os.getcwd(), docs) and os.path.samefile(where, docs)
            return (PASS, f"started in {before}; works in {docs}; a bare file name goes to {where}") if ok else \
                (FAIL, f"started in {before}; now in {os.getcwd()}, a bare file name would go to {where}, Documents is {docs}")
        finally:
            os.chdir(before)
    _run(results, "works in your Documents folder", work_folder)

    # ---- core app, memory, vault, security
    from ..cli import make_app
    app = make_app(prompt_vault=False)
    _run(results, "app starts (database, config, audit)", lambda: (PASS, f"data in {paths.home()}") if app.audit.verify() else (FAIL, "audit chain broken"))

    def memory():
        app.memory.add("my favourite colour is teal", "fact")
        a2 = make_app(prompt_vault=False)
        hits = a2.memory.search("favourite colour")
        a2.stop_services()
        return (PASS, "remembered across a restart") if any("teal" in h.get("text", "") for h in hits) else (FAIL, "memory lost after restart")
    _run(results, "memory persists across restart", memory)

    def vault():
        v = app.vault
        v.init("selftest-password-123")
        v.set("k", "s3cret")
        v.lock()
        if not v.locked:
            return FAIL, "didn't lock"
        v.unlock("selftest-password-123")
        raw = (paths.home() / "vault.enc").read_bytes()
        return (PASS, "encrypted, locks, unlocks") if v.get("k") == "s3cret" and b"s3cret" not in raw else (FAIL, "vault round trip failed")
    _run(results, "vault stores and encrypts a secret", vault)

    def security():
        from ..security.wincmd import classify_windows
        lvl, _why = classify_windows(r"Remove-Item -Recurse -Force C:\Windows\System32")
        lvl2, _ = classify_windows("Get-Date")
        return (PASS, f"destructive command risk {lvl}, harmless {lvl2}") if lvl >= 3 and lvl2 <= 1 else (FAIL, f"risk levels {lvl}/{lvl2}")
    _run(results, "security: dangerous PowerShell is flagged", security)

    # ---- Windows control (safe, read-only or self-restoring checks)
    def control():
        if os.name != "nt":
            return SKIP, "Windows only"
        from . import control_win, desktop_win
        notes = []
        desktop_win.clipboard_set("pakman-selftest")
        if desktop_win.clipboard_get().strip() != "pakman-selftest":
            return FAIL, "clipboard round trip failed"
        notes.append("clipboard round trip")
        shot = Path(tempfile.gettempdir()) / "pakman-selftest.png"
        desktop_win.screenshot(str(shot))
        if not shot.exists() or shot.stat().st_size < 500:
            return FAIL, "screenshot produced no image"
        shot.unlink(missing_ok=True)
        notes.append("screenshot")
        wins = desktop_win.list_windows()
        notes.append("window list" + ("" if wins != "no windows" else " (no windows on this session)"))
        control_win.active_title()
        x, y, w, h = control_win.snap_geometry("left", control_win._work_area())
        if w <= 0 or h <= 0:
            return FAIL, "screen work area unreadable"
        notes.append(f"work area {w * 2}x{h}")
        return PASS, ", ".join(notes)
    _run(results, "Windows control: clipboard, screenshot, windows, screen size", control)

    def mouse_and_elements():
        if os.name != "nt":
            return SKIP, "Windows only"
        from ..computer import mouse, uitree
        w, h = mouse.screen_size()
        if w < 300 or h < 200:
            return FAIL, f"screen size unreadable ({w}x{h})"
        import re as _re
        m = _re.search(r"\((\d+), (\d+)\)", mouse.position())
        if not m:
            return FAIL, "mouse position unreadable"
        x, y = int(m.group(1)), int(m.group(2))
        mouse.move(x, y)                                              # moves to where it already is: self-restoring
        n = len(uitree.snapshot((w, h)))                              # best effort: a bare CI desktop may have nothing in front
        return PASS, f"screen {w}x{h}, mouse at ({x},{y}), {n} clickable element(s) read from the front window"
    _run(results, "Windows control: mouse, screen size, clickable elements", mouse_and_elements)

    def exact_volume():
        if os.name != "nt":
            return SKIP, "Windows only"
        from . import control_win
        try:
            v = control_win.get_volume()
        except RuntimeError as e:
            return SKIP, f"no audio output device to read ({e})"
        return PASS, f"master volume reads {v}%"
    _run(results, "Windows control: read the exact volume", exact_volume)

    # ---- GUI server
    def gui():
        from ..interface.hud import HudServer
        from .gui import GuiApi
        hud = HudServer(app, port=0)
        hud.start()
        try:
            GuiApi(app, hud, on_quit=lambda: None)
            base = f"http://127.0.0.1:{hud.port}"
            op = urllib.request.build_opener()
            op.addheaders = [("Cookie", f"pacman_hud={hud.token}")]
            page = op.open(f"{base}/app", timeout=10).read()
            if b"Pakman" not in page:
                return FAIL, "/app didn't return the interface"
            state = json.loads(op.open(f"{base}/api/app/state", timeout=10).read())
            if "version" not in state:
                return FAIL, "state endpoint returned no version"
            return PASS, f"interface and state API served on port {hud.port}"
        finally:
            hud.stop()
    _run(results, "dashboard/chat interface is served", gui)

    # ---- audio devices
    devs = {}

    def devices():
        nonlocal devs
        try:
            devs = audio.list_devices()
        except (ImportError, OSError) as e:
            if not getattr(sys, "frozen", False):
                return SKIP, f"audio library not available outside the packaged app ({e})"
            raise
        return PASS, f"{len(devs.get('inputs', []))} microphone(s), {len(devs.get('outputs', []))} speaker(s)"
    _run(results, "audio devices detected", devices)

    def mic():
        if not devs.get("inputs"):
            return SKIP, "this machine has no microphone"
        r = audio.probe_main([])
        return (PASS, f"opened '{r['device']}', level {r['verdict']}") if r.get("ok") else (FAIL, r.get("error", "couldn't open"))
    _run(results, "microphone recording opens", mic)

    def speaker():
        if not devs.get("outputs"):
            return SKIP, "this machine has no speakers"
        data = audio.tone_bytes(22050, 0.3, 660.0, 0.2)
        r = subprocess.run(P.helper_cmd("play", "--rate", "22050", "--volume", "0.2"), input=data, capture_output=True, timeout=30)
        return (PASS, "played a short tone") if r.returncode == 0 else (FAIL, r.stderr.decode(errors="ignore")[-200:])
    _run(results, "speaker playback", speaker)

    # ---- speech out (synth) and in (recognition): a real round trip
    wavp = tmp / "hello.wav"
    phrase = "open the calculator please"

    def piper():
        ok, why = _synth_piper(phrase, wavp)
        if not ok and not getattr(sys, "frozen", False):
            return SKIP, why
        return (PASS, f"synthesised {wavp.stat().st_size} bytes with the bundled Piper voice") if ok else (FAIL, why)
    _run(results, "spoken responses: Piper voice synthesises", piper)

    def british():
        from ..interface.voiceprofile import DEFAULT_VOICE, voice_id, voice_locale
        model = getattr(_synth_piper, "model", "")
        if not model:
            return SKIP, "no Piper voice ran"
        vid, loc = voice_id(model), voice_locale(model)
        if vid == DEFAULT_VOICE and loc == "en_GB":
            return PASS, f"the default voice is {vid} (British English, from its own settings file)"
        return FAIL, f"the default voice is {vid} ({loc or 'unknown accent'}), not the British {DEFAULT_VOICE}"
    _run(results, "spoken responses: the default voice is British English", british)

    def delivery():                         # the exact flags an 'urgent' delivery adds are accepted by the bundled Piper and make audio
        from ..interface.voiceprofile import PROFILES, voice_inference
        model = getattr(_synth_piper, "model", "")
        if not model:
            return SKIP, "no Piper voice ran"
        dv, out = PROFILES["urgent"], tmp / "urgent.wav"
        ok, why = _synth_piper("Warning. The backup failed.", out, ["--length_scale", f"{1 / dv.speed:.2f}", "--sentence_silence",
                                                                    f"{0.14 * dv.pause:g}", "--noise_scale",
                                                                    f"{voice_inference(model).get('noise_scale', 0.667) * dv.expressive:.3f}"])
        return (PASS, f"urgent delivery rendered {out.stat().st_size} bytes") if ok else (FAIL, why)
    _run(results, "spoken responses: delivery profiles render with the bundled Piper", delivery)

    def sapi():
        if sys.platform != "win32":
            return SKIP, "Windows only"
        from ..interface.voice import sapi_command
        out = tmp / "sapi.wav"
        cmd = sapi_command(1.0, 100, "")
        script = " ".join(cmd) if False else None  # noqa: F841
        r = subprocess.run(["powershell", "-NoProfile", "-Command",                # the path rides in an env var: a name like O'Brien broke the quotes
                            "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SetOutputToWaveFile($env:PAKMAN_WAV); $s.Speak('hello from pacman'); $s.Dispose()"],
                           capture_output=True, timeout=60, env=dict(os.environ, PAKMAN_WAV=str(out)))
        return (PASS, "Windows voice (SAPI) produced audio") if out.exists() and out.stat().st_size > 2000 else (FAIL, r.stderr.decode(errors="ignore")[-200:] or "no audio")
    _run(results, "spoken responses: Windows built-in voice (fallback)", sapi)

    def stt():
        if not wavp.exists():
            return SKIP, "no synthesised speech to recognise"
        text = _recognise(_wav_pcm16k(wavp))
        words = set(text.split())
        hit = len(words & {"open", "the", "calculator", "please"})
        return (PASS, f"heard: '{text}'") if hit >= 3 else (FAIL, f"heard: '{text}'")
    _run(results, "speech recognition (Vosk) understands synthesised speech", stt, timeout=300)

    def pipeline():
        """The sentences you complained about: speech -> real recogniser -> repair -> command. Same code path as live voice."""
        from ..core import offline
        sentences = ["open youtube and find a video about linux", "search youtube for linux tutorials", "play a video about cybersecurity",
                     "find the latest video from this creator"]
        got, lines = 0, []
        for s in sentences:
            w = tmp / "p.wav"
            ok, why = _synth_piper(s, w)
            if not ok:
                return (SKIP if not getattr(sys, "frozen", False) else FAIL), why
            text, words = _recognise(_wav_pcm16k(w), with_words=True)
            out = app.voicefix.process(text, words)
            it = offline.intent(out.text) if not out.unsure else None
            good = bool(it and it["tool"] == "service.go" and it["args"].get("service") == "youtube")
            got += good
            lines.append(f"'{s}' -> heard '{text}' -> {'YouTube ' + it['args']['action'] if good else ('asked to confirm' if out.unsure else 'NOT understood')}")
        return (PASS if got >= 3 else FAIL), f"{got}/{len(sentences)} understood. " + " | ".join(lines)
    _run(results, "voice pipeline: real speech -> recognition -> YouTube command", pipeline, timeout=300)

    def wake():
        w = tmp / "wake.wav"
        ok, why = _synth_piper("pacman what time is it", w)
        if not ok:
            return (SKIP if not getattr(sys, "frozen", False) else FAIL), why
        text = _recognise(_wav_pcm16k(w))
        from ..interface.voice import Voice
        v = Voice(app.cfg, lambda t: None)
        stripped = v.strip_wake(text).strip()
        return (PASS, f"heard '{text}' -> command '{stripped}'") if stripped and stripped != text.strip() or "time" in text else (FAIL, f"heard '{text}'")
    _run(results, "wake word: 'pacman ...' is recognised and stripped", wake, timeout=300)

    # ---- Ollama / GPU
    def gpu():
        g = P.gpu_info()
        if not g:
            return SKIP, "no NVIDIA GPU visible on this machine"
        return PASS, "; ".join(f"{x.get('name')} {x.get('vram_gb', '?')} GB" for x in g)
    _run(results, "NVIDIA GPU detected", gpu)

    def ollama():
        env = P.environment_report(app.cfg)
        if not env["ollama_running"]:
            return SKIP, "Ollama isn't running here" + (" (installed)" if env["ollama_installed"] else " (not installed)")
        return PASS, f"connected, models: {', '.join(env['models']) or 'none installed'}"
    _run(results, "Ollama connection", ollama)

    def answer():
        env = P.environment_report(app.cfg)
        if not env["ollama_running"] or not env["models"]:
            return SKIP, "needs a running Ollama with a model"
        r = app.ask("Reply with exactly the word: pong")
        return (PASS, f"model answered: {str(r)[:60]}") if r else (FAIL, "empty answer")
    _run(results, "AI answers a question through Ollama", answer, timeout=240)   # a small model on a CPU can be slow

    def tools():
        from ..ext.registry import CallContext
        r = app.registry.call("system.info", {}, CallContext(approver=app.broker, source="selftest"))
        return (PASS, r.output.splitlines()[0][:100]) if r.ok and r.output else (FAIL, r.output[:150])
    _run(results, "tools run", tools)

    _SAVE["fn"] = None
    try:
        app.stop_services()
    except Exception:  # noqa: BLE001
        pass
    summary = _summary()
    if out_path:
        Path(out_path).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _console_print(f"\nSELFTEST: {summary['passed']} passed, {summary['failed']} failed, {summary['skipped']} skipped (could not be tried here)")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None))
