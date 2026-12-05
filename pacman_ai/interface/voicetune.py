"""Microphone calibration + Whisper push-to-talk helpers. The maths is pure (testable); only `pacman-ai voice-tune` touches the microphone.

`voice-tune` records a few seconds of ROOM SILENCE and then you speaking, and sets `voice.speech_peak` (how loud counts as speech) so the
mic neither triggers on fan noise nor misses a quiet voice, and `voice.silence_secs` (how long a pause ends a sentence) from how you pace."""
from __future__ import annotations

import os
import struct
import tempfile
import wave

CHUNK = 3200                  # bytes per read = 0.1 s of 16 kHz 16-bit mono
JUNK = {"", "you", "thank you", "thanks for watching", "thank you for watching", "bye", "the", "uh", "um", "hmm"}   # what Whisper invents from silence


def chunk_peaks(pcm: bytes, size: int = CHUNK) -> list[int]:
    out = []
    for i in range(0, len(pcm) - size + 1, size):
        n = size // 2
        out.append(max((abs(x) for x in struct.unpack("<" + "h" * n, pcm[i:i + size])), default=0))
    return out


def _pct(vals: list[int], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return float(s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))])


def recommend(quiet: list[int], speech: list[int]) -> dict:
    """Peaks per 0.1 s chunk of silence and of speech -> {speech_peak, silence_secs?, problems, noise, voice}."""
    problems = []
    noise = _pct(quiet, 0.95)                         # the loudest the room gets when nobody talks
    loud = [p for p in speech if p > noise]
    voice = _pct(loud, 0.5) if loud else 0.0           # a typical voiced chunk
    if len(speech) < 10 or not loud:
        return {"speech_peak": None, "noise": noise, "voice": voice, "problems": ["I heard no speech - check the microphone (pavucontrol / alsamixer) and try again."]}
    if voice < 1200:
        problems.append("Your voice is very quiet on this mic. Raise the input volume (alsamixer / pavucontrol) or move closer.")
    if voice > 0 and noise > voice * 0.5:
        problems.append("The room is almost as loud as your voice - fan or music nearby? Expect misses; a headset mic helps a lot.")
    if voice >= 31000:
        problems.append("Your voice is clipping (too loud). Lower the input volume a little.")
    pick = max(noise * 2.0, min(voice * 0.30, noise * 4.0 + 600))      # well above the room, well below your voice
    pick = max(400.0, min(pick, voice * 0.6, 8000.0))
    return {"speech_peak": int(round(pick, -1)), "noise": noise, "voice": voice, "problems": problems}


def pauses(speech: list[int], threshold: int) -> float | None:
    """Longest pause (seconds) INSIDE speech, i.e. between the first and last loud chunk - to size silence_secs so a thinking pause doesn't end the sentence."""
    loud = [i for i, p in enumerate(speech) if p >= threshold]
    if len(loud) < 2:
        return None
    best = run = 0
    for p in speech[loud[0]:loud[-1] + 1]:
        run = run + 1 if p < threshold else 0
        best = max(best, run)
    return best / 10.0


def silence_secs_for(longest_pause: float | None, current: float = 1.2) -> float:
    if longest_pause is None:
        return current
    return round(max(0.8, min(2.0, longest_pause + 0.5)), 1)


def pcm_to_wav(pcm: bytes, path: str) -> str:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return path


def clean_whisper(text: str) -> str:
    """Whisper hallucinates 'Thank you.' from silence/noise. Drop that, keep real words."""
    t = " ".join((text or "").split())
    if t.lower().strip(" .!,?") in JUNK:
        return ""
    return t


def transcribe_pcm(pcm: bytes, transcriber) -> tuple[str, str]:
    """Whisper-family engines only (faster-whisper / whisper.cpp). Returns (text, engine_name); ('', '') if none is ready."""
    engines = [e for e in transcriber.engines() if getattr(e, "name", "") != "vosk"]
    for e in engines:
        ok, _why = e.available()
        if not ok:
            continue
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="pm-ptt-")
        os.close(fd)
        try:
            pcm_to_wav(pcm, path)
            segs = e.transcribe(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        return clean_whisper(" ".join(s.text for s in segs)), e.name
    return "", ""
