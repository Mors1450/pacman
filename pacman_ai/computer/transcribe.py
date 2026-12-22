"""Speech-to-text for recordings (lectures, meetings, voice memos). Everything runs on your machine.

Three engines, best first; the first one installed is used (override with `transcribe.engine`):

  faster_whisper  - pip install faster-whisper       (best accuracy, punctuation, any language; downloads a model once)
  whisper_cpp     - the `whisper-cli` program + a ggml model file (config `transcribe.whisper_model`)
  vosk            - what Pakman's voice control already uses (fast, lighter, no punctuation)

Each returns timestamped Segments, so notes can say *when* something was said."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path

RATE = 16000


class TranscribeError(Exception):
    pass


@dataclass
class Segment:
    start: float
    end: float
    text: str


def clock(t: float) -> str:
    t = int(max(0, t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def to_text(segments: list[Segment]) -> str:
    return " ".join(s.text.strip() for s in segments if s.text.strip())


def timestamped(segments: list[Segment]) -> str:
    return "\n".join(f"[{clock(s.start)}] {s.text.strip()}" for s in segments if s.text.strip())


def duration_of(path: str | Path) -> float:
    """Seconds of audio (0 if unknown)."""
    try:
        with wave.open(str(path), "rb") as w:
            if w.getnframes() > 0:
                return w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError, OSError):
        pass
    if shutil.which("ffprobe"):
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nk=1:nw=1", str(path)],
                               capture_output=True, text=True, timeout=30)
            return float(r.stdout.strip() or 0)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return 0.0


def pcm_chunks(path: str | Path, chunk: int = 32000):
    """Yield raw 16 kHz mono 16-bit audio from any audio/video file. WAVs in that format are read directly; the rest need ffmpeg."""
    path = str(path)
    try:
        with wave.open(path, "rb") as w:
            if w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getnframes() > 0:
                while True:
                    data = w.readframes(chunk // 2)
                    if not data:
                        return
                    yield data
    except (wave.Error, EOFError):
        pass
    except OSError as e:
        raise TranscribeError(f"can't read {path}: {e}") from e
    if not shutil.which("ffmpeg"):
        raise TranscribeError("this audio needs ffmpeg to be read: winget install --id Gyan.FFmpeg -e")
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(RATE), "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        got = False
        while True:
            data = p.stdout.read(chunk)
            if not data:
                break
            got = True
            yield data
        if not got:
            raise TranscribeError("ffmpeg couldn't read any audio from that file")
    finally:
        p.kill()


def to_wav16(path: str | Path, out: str | Path) -> str:
    """Convert anything to a 16 kHz mono WAV (needed by whisper.cpp)."""
    if not shutil.which("ffmpeg"):
        raise TranscribeError("converting audio needs ffmpeg: winget install --id Gyan.FFmpeg -e")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", str(out)],
                       capture_output=True, text=True, timeout=3600)
    if r.returncode:
        raise TranscribeError("ffmpeg couldn't convert that file: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1])
    return str(out)


# ---------------------------------------------------------------------------- engines
class VoskEngine:
    name = "vosk"

    def __init__(self, model_path: str | None, factory=None):
        self.model_path, self.factory = model_path, factory

    def available(self) -> tuple[bool, str]:
        if self.factory:
            return True, ""
        try:
            import vosk  # noqa: F401
        except ImportError:
            return False, "pip install vosk (pacman-ai voice-setup)"
        if not self.model_path or not os.path.isdir(self.model_path):
            return False, "no Vosk model (pacman-ai voice-setup)"
        return True, ""

    def transcribe(self, path, progress=None) -> list[Segment]:
        if self.factory:
            rec = self.factory()
        else:
            import vosk
            vosk.SetLogLevel(-1)
            rec = vosk.KaldiRecognizer(vosk.Model(self.model_path), RATE)
            rec.SetWords(True)
        segs: list[Segment] = []
        total = duration_of(path) or 0.0
        done = 0.0

        def take(raw: str):
            r = json.loads(raw)
            words = r.get("result") or []
            text = (r.get("text") or "").strip()
            if text:
                if words:
                    segs.append(Segment(float(words[0].get("start", 0)), float(words[-1].get("end", 0)), text))
                else:
                    segs.append(Segment(done, done, text))
        for data in pcm_chunks(path):
            done += len(data) / 2 / RATE
            if rec.AcceptWaveform(data):
                take(rec.Result())
            if progress and total:
                progress(min(0.99, done / total))
        take(rec.FinalResult())
        return segs


class WhisperCppEngine:
    name = "whisper_cpp"

    def __init__(self, binary: str | None, model: str | None, run=None):
        self.binary, self.model, self.run = binary, model, run or (lambda a: subprocess.run(a, capture_output=True, text=True, timeout=7200))

    def available(self) -> tuple[bool, str]:
        if not self.binary:
            return False, "install whisper.cpp (the whisper-cli program)"
        if not self.model or not os.path.isfile(os.path.expanduser(self.model)):
            return False, "set transcribe.whisper_model to a ggml model file (e.g. ggml-base.en.bin)"
        return True, ""

    def transcribe(self, path, progress=None) -> list[Segment]:
        with tempfile.TemporaryDirectory(prefix="pm-whisper-") as tmp:
            wav = to_wav16(path, Path(tmp) / "in.wav")
            out = str(Path(tmp) / "out")
            r = self.run([self.binary, "-m", os.path.expanduser(self.model), "-f", wav, "-oj", "-of", out, "-np"])
            if getattr(r, "returncode", 0):
                raise TranscribeError("whisper.cpp failed: " + ((getattr(r, "stderr", "") or "").strip().splitlines() or ["unknown error"])[-1])
            try:
                data = json.loads(Path(out + ".json").read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise TranscribeError("whisper.cpp produced no readable output") from e
        segs = []
        for item in data.get("transcription", []):
            off = item.get("offsets", {})
            text = (item.get("text") or "").strip()
            if text:
                segs.append(Segment(off.get("from", 0) / 1000.0, off.get("to", 0) / 1000.0, text))
        return segs


class FasterWhisperEngine:
    name = "faster_whisper"

    def __init__(self, size: str = "small", factory=None):
        self.size, self.factory, self._model = size, factory, None

    def available(self) -> tuple[bool, str]:
        if self.factory:
            return True, ""
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False, "the optional faster-whisper speech component isn't in this Pakman build"
        return True, ""

    def _local(self) -> str | None:
        """The Whisper model bundled with the Windows app (no download) when no specific other model was asked for."""
        if os.path.isdir(str(self.size)):
            return str(self.size)
        try:
            from ..interface.stt import model_dir

            class _C:
                @staticmethod
                def get(key, default=None):
                    return default
            return model_dir(_C())
        except Exception:  # noqa: BLE001
            return None

    def transcribe(self, path, progress=None) -> list[Segment]:
        if self._model is None:
            if self.factory:
                self._model = self.factory()
            else:
                from faster_whisper import WhisperModel
                self._model = WhisperModel(self._local() or self.size, device="cpu", compute_type="int8")
        total = duration_of(path) or 0.0
        out = []
        it, _info = self._model.transcribe(str(path), vad_filter=True, beam_size=1)
        for s in it:
            if (s.text or "").strip():
                out.append(Segment(float(s.start), float(s.end), s.text.strip()))
            if progress and total:
                progress(min(0.99, float(s.end) / total))
        return out


class Transcriber:
    def __init__(self, cfg, engines: list | None = None):
        self.cfg = cfg
        self._engines = engines

    def engines(self) -> list:
        if self._engines is not None:
            return self._engines
        from ..interface.voice import Voice
        model = None
        try:
            model = Voice(self.cfg, lambda t: None)._model_path()
        except Exception:  # noqa: BLE001
            pass
        binary = shutil.which("whisper-cli") or shutil.which("whisper-cpp")
        return [FasterWhisperEngine(self.cfg.get("transcribe.model", "small")),
                WhisperCppEngine(binary, self.cfg.get("transcribe.whisper_model", "")), VoskEngine(model)]

    def pick(self):
        want = str(self.cfg.get("transcribe.engine", "auto")).lower()
        problems = []
        for e in self.engines():
            if want not in ("auto", e.name):
                continue
            ok, why = e.available()
            if ok:
                return e
            problems.append(f"{e.name}: {why}")
        raise TranscribeError("no speech-to-text engine is ready. Easiest: pacman-ai voice-setup (Vosk), or better accuracy: "
                              "the optional faster-whisper speech component isn't in this Pakman build.  [" + "; ".join(problems) + "]")

    def transcribe(self, path, progress=None) -> tuple[list[Segment], str]:
        eng = self.pick()
        return eng.transcribe(path, progress), eng.name
