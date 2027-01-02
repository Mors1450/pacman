"""Accurate ears: Whisper (faster-whisper, bundled in the Windows installer, offline, free) re-hears every finished request.

Vosk stays the always-on listener: it's tiny and fast, so it does the wake word and notices when you've finished talking.
But Vosk's small vocabulary turns real sentences into things like "An air drops." So the moment a request ends, the same
audio goes through Whisper, which is far better at real speech, names and accents, and Pakman acts on Whisper's words.

Model: bundled `whisper/distil-small.en` (about 332 MB; distilled for fast CPU inference), with `base.en` / `small.en` as fallbacks, or `voice.whisper_model` (a folder
or a size name), or a folder in the data dir. Turn it off with voice.stt_engine = "vosk"."""
from __future__ import annotations

import array
import os
import re
import threading
import time
from pathlib import Path

# what Whisper famously "hears" in silence or noise - never act on these alone
HALLUCINATIONS = re.compile(r"^(?:thank you\.?|thanks for watching!?|thank you for watching\.?|you|bye\.?|\.+|okay\.?|so\.?|"
                            r"subtitles by .*|\[.*\]|\(.*\)|music|applause)$", re.I)


def peak(pcm: bytes) -> int:
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    return max((abs(x) for x in a), default=0)


def model_dir(cfg) -> str | None:
    """Where the Whisper model is: your setting, the installer's copy, or the data folder."""
    want = str(cfg.get("voice.whisper_model", "") or "").strip()
    cands = []
    if want:
        cands.append(Path(os.path.expanduser(want)))
    try:
        from ..winapp.platform import bundled
        cands += [bundled("whisper", "distil-small.en"), bundled("whisper", "base.en"), bundled("whisper", "small.en")]
    except Exception:  # noqa: BLE001
        pass
    try:
        from .. import paths
        cands += [paths.home() / "whisper" / "distil-small.en", paths.home() / "whisper" / "base.en", paths.home() / "whisper" / "small.en"]
    except Exception:  # noqa: BLE001
        pass
    for c in cands:
        if c.is_dir() and (c / "model.bin").is_file():
            return str(c)
    return None


class WhisperEars:
    def __init__(self, cfg, factory=None):
        self.cfg = cfg
        self.factory = factory                  # tests: () -> object with .transcribe(audio, **kw)
        self._model = None
        self._lock = threading.Lock()
        self.error = ""
        self.last_verdict = ""
        self.last_secs = 0.0
        self.device = ""

    def wanted(self) -> bool:
        return str(self.cfg.get("voice.stt_engine", "auto")).lower() in ("auto", "whisper")

    def available(self) -> bool:
        if self.factory is not None:
            return True
        if self.error:
            return False
        try:
            import faster_whisper  # noqa: F401
        except Exception as e:  # noqa: BLE001 - ImportError or a broken DLL
            self.error = f"faster-whisper isn't installed ({type(e).__name__})"
            return False
        if not model_dir(self.cfg):
            self.error = "no Whisper model found"
            return False
        return True

    def _load(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                if self.factory is not None:
                    self._model = self.factory()
                else:
                    from faster_whisper import WhisperModel
                    path = model_dir(self.cfg)
                    threads = max(2, min(8, (os.cpu_count() or 4) - 1))
                    try:                                      # a GPU if CUDA libraries are present; otherwise the CPU (int8 is fast and small)
                        if not self.cfg.get("voice.whisper_gpu", True):
                            raise RuntimeError("gpu off")
                        import ctranslate2
                        if ctranslate2.get_cuda_device_count() < 1:
                            raise RuntimeError("no CUDA device")
                        m = WhisperModel(path, device="cuda", compute_type="float16")
                        import numpy as np
                        list(m.transcribe(np.zeros(8000, dtype=np.float32), language="en", beam_size=1)[0])   # missing cuBLAS shows up HERE, not at load
                        self._model, self.device = m, "gpu"
                    except Exception:  # noqa: BLE001
                        self._model = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=threads)
                        self.device = "cpu"
        return self._model

    def warm_up(self) -> bool:
        """Load the model in the background so the first request isn't slow."""
        if not (self.wanted() and self.available()):
            return False
        try:
            self.hear(b"\x00\x00" * 8000, force=True)
            return True
        except Exception as e:  # noqa: BLE001
            self.error = f"Whisper failed to start: {e}"[:200]
            return False

    def hear(self, pcm: bytes, hint: str = "", force: bool = False) -> str:
        """Text for 16 kHz mono s16 audio, or "" (silence, noise, or Whisper unavailable). `last_verdict` says which '' it was:
        'no_speech' / 'hallucination' (Whisper is sure nobody spoke - the noise gate then drops Vosk's guess too), 'unsure'
        (low confidence: Vosk's words may stand), 'speech', or '' (Whisper didn't run)."""
        self.last_verdict = ""
        if not force and (not self.wanted() or not self.available()):
            return ""
        if not force and (len(pcm) < 16000 or peak(pcm) < 400):          # under half a second, or nothing loud enough to be speech
            self.last_verdict = "no_speech"
            return ""
        import numpy as np
        audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        t0 = time.time()
        segs, _info = self._load().transcribe(audio, language="en", beam_size=1, best_of=1, temperature=0.0, vad_filter=False,
                                              condition_on_previous_text=False, without_timestamps=True,
                                              initial_prompt=(hint or "Pakman, open Spotify, play music, pull up, YouTube, Chrome, Discord.")[:200])
        # Materialise once: faster-whisper yields a generator, and its segment metadata
        # tells us when a plausible-looking transcript was actually silence/noise.
        segments = list(segs)
        text = " ".join((s.text or "").strip() for s in segments).strip()
        self.last_secs = time.time() - t0
        if not text or HALLUCINATIONS.match(text.strip()):
            self.last_verdict = "hallucination" if text else "no_speech"
            return ""
        # Older/fake backends may not expose these fields. In that case preserve the
        # existing behaviour; when they do, reject low-confidence/no-speech output so
        # the caller falls back to Vosk instead of executing a hallucinated command.
        no_speech = [float(s.no_speech_prob) for s in segments if getattr(s, "no_speech_prob", None) is not None]
        logprobs = [float(s.avg_logprob) for s in segments if getattr(s, "avg_logprob", None) is not None]
        if no_speech and sum(no_speech) / len(no_speech) >= 0.60:
            self.last_verdict = "no_speech"
            return ""
        if logprobs and sum(logprobs) / len(logprobs) <= -1.0:
            self.last_verdict = "unsure"
            return ""
        self.last_verdict = "speech"
        return text


def hear_file(ears: "WhisperEars", path: str, max_seconds: float = 120.0) -> str:
    """Text of an audio file (a phone voice note: OGG/Opus, M4A, MP3, WAV), transcribed on this PC. faster-whisper decodes
    the file itself (PyAV). Same hallucination and no-speech filters as live speech; '' when unsure or unavailable."""
    if not ears.available():
        return ""
    segs, info = ears._load().transcribe(str(path), language="en", beam_size=1, best_of=1, temperature=0.0, vad_filter=True,
                                         condition_on_previous_text=False, without_timestamps=True)
    if getattr(info, "duration", 0) and float(info.duration) > max_seconds + 1:
        return ""
    segments = list(segs)
    text = " ".join((x.text or "").strip() for x in segments).strip()
    if not text or HALLUCINATIONS.match(text):
        return ""
    no_speech = [float(x.no_speech_prob) for x in segments if getattr(x, "no_speech_prob", None) is not None]
    if no_speech and sum(no_speech) / len(no_speech) >= 0.60:
        return ""
    return text


def pick(vosk_text: str, whisper_text: str) -> str:
    """Whisper's words when it heard something; Vosk's otherwise (and when Whisper only produced punctuation)."""
    w = (whisper_text or "").strip()
    return w if re.search(r"[A-Za-z0-9]", w) else (vosk_text or "").strip()
