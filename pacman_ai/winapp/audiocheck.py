"""The real audio check: nine steps, each proven with evidence (never "the device is in a list, so it works").

 1 microphones found        5 speech recognised (you say "testing one two three")
 2 microphone opens         6 speakers found
 3 sound really captured    7 sound really played (seconds sent to which speaker)
 4 capture level            8 the voice engine really produced speech audio
                            9 interrupting really stops it (measured)

Whether YOU hear the speaker can't be measured by a program; step 7 says where the sound went and the "Can you hear me?" check
(winapp/hearcheck.py) asks you. Every hardware touch goes through `hooks`, so the logic is tested with fakes."""
from __future__ import annotations

import array
import json
import os
import subprocess
import tempfile
import threading
import time

PASS, FAIL, WARN, SKIP = "pass", "fail", "warn", "skip"
NAMES = ["Microphones found", "Microphone opens", "Sound is captured", "Microphone level", "Speech is recognised",
         "Speakers found", "Sound is played", "Voice makes speech", "Interrupting stops it"]
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def peak_of(pcm: bytes) -> int:
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    return max((abs(x) for x in a), default=0)


class Hooks:
    """The real thing: the same recorder, player and voice engine Pakman uses for talking to you."""

    def __init__(self, app):
        self.app = app

    def voice(self):
        from ..interface.voice import Voice
        v = getattr(self.app, "voice", None)
        return v if v is not None else Voice(self.app.cfg, lambda *_: None)

    def devices(self) -> dict:
        if os.name == "nt":
            from . import audio
            return audio.list_devices()
        import shutil
        out: dict = {"inputs": [], "outputs": []}
        if shutil.which("pactl"):
            for kind, key in (("sources", "inputs"), ("sinks", "outputs")):
                r = subprocess.run(["pactl", "list", "short", kind], capture_output=True, text=True, timeout=5)
                for line in r.stdout.splitlines():
                    parts = line.split("\t")
                    if len(parts) > 1 and not parts[1].endswith(".monitor"):
                        out[key].append({"name": parts[1], "virtual": False})
        elif shutil.which("arecord"):
            r = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5)
            out["inputs"] = [{"name": ln.strip(), "virtual": False} for ln in r.stdout.splitlines() if ln.startswith("card")]
            r = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=5)
            out["outputs"] = [{"name": ln.strip(), "virtual": False} for ln in r.stdout.splitlines() if ln.startswith("card")]
        return out

    def record(self, secs: float) -> tuple[bytes, str]:
        """(raw 16 kHz mono audio, error). Uses Pakman's own recorder command."""
        cmd = self.voice()._recorder()
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except OSError as e:
            return b"", f"the recorder couldn't start ({e})"
        buf, end = bytearray(), time.time() + secs
        try:
            while time.time() < end:
                chunk = p.stdout.read(3200)
                if not chunk:
                    break
                buf += chunk
        finally:
            p.kill()
        return bytes(buf), "" if buf else "the recorder gave no audio at all"

    def recognise(self, pcm: bytes) -> str:
        v = self.voice()
        e = v.ears() if hasattr(v, "ears") else None
        text = e.hear(pcm, v.whisper_hint()) if e is not None else ""      # the same ears that hear your requests (Whisper when bundled)
        return text or v._vosk_text(pcm)

    def play_tone(self) -> tuple[int, dict]:
        rep = os.path.join(tempfile.gettempdir(), f"pm-play-{os.getpid()}.json")
        if os.name == "nt":
            from .platform import helper_cmd
            dev = str(self.app.cfg.get("audio.output_device", "auto") or "auto")
            r = subprocess.run(helper_cmd("tone", "--device", dev, "--report-file", rep), capture_output=True, timeout=30, creationflags=NO_WINDOW)
            try:
                return r.returncode, json.loads(open(rep, encoding="utf-8").read())
            except (OSError, ValueError):
                return r.returncode, {}
        from . import audio
        player = self.voice()._player(22050)
        if not player:
            return 2, {}
        tone = audio.tone_bytes()
        r = subprocess.run(player, input=tone, capture_output=True, timeout=30)
        return r.returncode, {"bytes": len(tone), "seconds": round(len(tone) / 2 / 22050, 2), "device": player[0], "peak": 16000}

    def speech_audio(self, text: str) -> tuple[str, int, str]:
        """(engine, bytes of speech audio produced, error) - renders speech WITHOUT playing it."""
        v = self.voice()
        eng = v.engine()
        if eng == "piper":
            cmd, _player = v._tts_cmds(text)
            try:
                r = subprocess.run(cmd, input=(text + "\n").encode(), capture_output=True, timeout=60, creationflags=NO_WINDOW)
            except (OSError, subprocess.SubprocessError) as e:
                return eng, 0, str(e)[:120]
            return eng, len(r.stdout), (r.stderr.decode("utf-8", "replace").strip().splitlines() or [""])[-1][:160] if not r.stdout else ""
        if eng == "sapi":
            wav = os.path.join(tempfile.gettempdir(), f"pm-sapi-{os.getpid()}.wav")
            ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  f"$s.SetOutputToWaveFile('{wav}'); $s.Speak([Console]::In.ReadToEnd()); $s.Dispose()")
            try:
                subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], input=text.encode(), capture_output=True,
                               timeout=60, creationflags=NO_WINDOW)
                n = max(0, os.path.getsize(wav) - 44)
                os.remove(wav)
                return eng, n, ""
            except (OSError, subprocess.SubprocessError) as e:
                return eng, 0, str(e)[:120]
        return eng, 0, "no voice engine"

    def interrupt(self) -> tuple[float | None, str]:
        """Start saying a long sentence for real, interrupt it, and measure how long until the sound processes are gone."""
        v = self.voice()
        if v.engine() == "none":
            return None, "no voice engine"
        t = threading.Thread(target=v._say_now, args=("This is a long test sentence that should be cut off almost as soon as it starts, "
                                                       "because interrupting me must always work right away.",), daemon=True)
        t.start()
        time.sleep(1.0)
        procs = [p for p in getattr(v, "_procs", []) if p.poll() is None]
        if not procs:
            t.join(15)
            return None, "it finished before I could interrupt it"
        t0 = time.time()
        v.shut_up()
        for p in procs:
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                return None, "the sound kept playing for more than 3 seconds"
        return time.time() - t0, ""


class AudioCheck:
    def __init__(self, app, hooks=None):
        self.app = app
        self.hooks = hooks or Hooks(app)
        self.steps = [{"n": i + 1, "name": n, "status": "", "detail": ""} for i, n in enumerate(NAMES)]
        self.running = False
        self.prompt = ""
        self.lock = threading.Lock()

    def state(self) -> dict:
        return {"running": self.running, "prompt": self.prompt, "steps": [dict(s) for s in self.steps]}

    def _set(self, i: int, status: str, detail: str) -> None:
        self.steps[i - 1].update(status=status, detail=detail)

    def start(self) -> dict:
        with self.lock:
            if self.running:
                return self.state()
            self.running = True
            for s in self.steps:
                s.update(status="", detail="")
        threading.Thread(target=self._safe_run, daemon=True, name="pakman-audiocheck").start()
        return self.state()

    def _safe_run(self) -> None:
        try:
            self.run()
        finally:
            self.running = False
            self.prompt = ""

    def run(self) -> list[dict]:
        h = self.hooks
        # 1, 6: devices
        try:
            devs = h.devices()
        except Exception as e:  # noqa: BLE001
            devs = {"inputs": [], "outputs": [], "error": str(e)}
        ins = [d for d in devs.get("inputs", []) if not d.get("virtual")]
        outs = [d for d in devs.get("outputs", []) if not d.get("virtual")]
        self._set(1, PASS if ins else FAIL, ", ".join(d["name"] for d in ins[:4]) if ins else
                  "Windows reports no microphone. Plug one in, or check Settings > Privacy > Microphone.")
        # 2-4: open, capture, level (one real recording)
        if ins:
            self.prompt = "Checking the microphone - make some noise or talk for 3 seconds."
            pcm, err = h.record(3.0)
            self._set(2, PASS if pcm else FAIL, "it opened and sent audio" if pcm else (err or "it wouldn't open") +
                      ". Another app may be using it exclusively, or microphone access is off for desktop apps.")
            secs = len(pcm) / 32000
            self._set(3, PASS if secs >= 2.0 else FAIL if not pcm else WARN, f"{secs:.1f} of 3 seconds of audio arrived")
            pk = peak_of(pcm)
            if not pcm:
                self._set(4, SKIP, "no audio to measure")
            else:
                self._set(4, PASS if pk >= 600 else WARN if pk >= 60 else FAIL,
                          f"loudest sound {pk} of 32767 - " + ("good" if pk >= 600 else "very quiet: raise the mic level in Windows Sound settings" if pk >= 60
                                                             else "silence: the mic is muted, switched off, or it's the wrong mic"))
            # 5: speech recognition
            if pcm and pk >= 60:
                self.prompt = "Now say: \"testing one two three\""
                pcm2, _ = h.record(4.0)
                self.prompt = ""
                try:
                    text = h.recognise(pcm2) if pcm2 else ""
                except Exception as e:  # noqa: BLE001
                    text, err = "", str(e)
                good = any(w in text.lower() for w in ("test", "one", "two", "three"))
                self._set(5, PASS if good else WARN if text else FAIL,
                          f"I heard: \"{text}\"" if text else "I didn't make out any words. Try the mic closer, or pick another mic on the Voice page.")
            else:
                self._set(5, SKIP, "needs a working microphone first")
        else:
            for i in (2, 3, 4, 5):
                self._set(i, SKIP, "no microphone")
        self.prompt = ""
        # 6-7: speakers
        self._set(6, PASS if outs else FAIL, ", ".join(d["name"] for d in outs[:4]) if outs else "Windows reports no speakers or headphones.")
        try:
            code, rep = h.play_tone()
        except Exception as e:  # noqa: BLE001
            code, rep = 2, {"error": str(e)}
        if code == 0 and rep.get("bytes", 0) > 0:
            self._set(7, PASS, f"sent {rep.get('seconds', '?')} s of sound to {rep.get('device') or 'your default speaker'}. "
                              "If you heard nothing, run \"Can you hear me?\" - it tries each speaker with you.")
        else:
            self._set(7, FAIL, "no speaker accepted the sound" + (f" ({rep.get('error')})" if rep.get("error") else "") + ".")
        # 8: the voice engine
        try:
            eng, n, err = h.speech_audio("Testing my voice.")
        except Exception as e:  # noqa: BLE001
            eng, n, err = "?", 0, str(e)
        name = {"piper": "my normal voice (Piper)", "sapi": "the Windows voice"}.get(eng, eng)
        self._set(8, PASS if n > 8000 else FAIL, f"{name} made {n / 44100:.1f} s of speech audio" if n > 8000 else
                  f"{name} made no speech audio" + (f": {err}" if err else "") + ". I switch to the Windows voice when that happens.")
        # 9: interruption
        try:
            dt, err = h.interrupt()
        except Exception as e:  # noqa: BLE001
            dt, err = None, str(e)
        if dt is None:
            self._set(9, WARN if "finished" in err else FAIL, err or "couldn't test")
        else:
            self._set(9, PASS if dt <= 0.5 else WARN, f"stopped {dt:.2f} s after being interrupted" + ("" if dt <= 0.5 else " (should be under 0.5 s)"))
        try:
            self.app.audit.log("audio_check", result=" ".join(f"{s['n']}:{s['status']}" for s in self.steps))
        except Exception:  # noqa: BLE001
            pass
        return self.state()["steps"]

    def text(self) -> str:
        mark = {PASS: "OK ", FAIL: "NO ", WARN: "?? ", SKIP: "-- ", "": "   "}
        return "\n".join(f"{mark[s['status']]}{s['n']}. {s['name']}: {s['detail']}" for s in self.steps)
