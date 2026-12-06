"""Echo cancellation, so Pakman can hear YOU while its own voice comes out of the speakers.

Pakman knows exactly what it is playing, so it can predict what the microphone will pick up of it (the echo) and subtract that. This is a
partitioned-block frequency-domain adaptive filter (the kind inside video-call software): it learns the room + speaker + microphone path in
about a second of speech, copes with up to `parts * block` of delay (~0.5 s), and freezes learning while you are talking over it.

  RefTimeline     what was sent to the speakers and WHEN it plays (the TTS stream is faster than real time, so playback time is simulated)
  EchoCanceller   the adaptive filter: (microphone block, reference block) -> microphone with the echo taken out
  EchoGuard       what the voice loop uses: bytes in, bytes out, plus `erle` (how many dB of echo it is removing) for the health panel

Everything is plain numpy (bundled) and is tested offline against a simulated room."""
from __future__ import annotations

import threading
import time

import numpy as np

RATE = 16000


class RefTimeline:
    """The audio Pakman has handed to the speakers, laid out on a wall-clock timeline at 16 kHz."""

    def __init__(self, rate: int = RATE, keep_secs: float = 8.0):
        self.rate, self.keep = rate, int(keep_secs * rate)
        self.buf = np.zeros(0, dtype=np.float32)
        self.t0 = 0.0
        self._lock = threading.Lock()

    @property
    def end_t(self) -> float:
        return self.t0 + len(self.buf) / self.rate

    def push(self, pcm: bytes, src_rate: int, now: float | None = None) -> None:
        """Add 16-bit mono audio. A new utterance starts `now`; audio that follows directly continues where the last ended."""
        if not pcm:
            return
        x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        if src_rate != self.rate and len(x) > 1:
            n = int(len(x) * self.rate / src_rate)
            x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
        now = time.time() if now is None else now
        with self._lock:
            if not len(self.buf):
                self.t0 = now
            elif now > self.end_t:                                          # silence since the last audio finished
                self.buf = np.concatenate([self.buf, np.zeros(int(round((now - self.end_t) * self.rate)), dtype=np.float32)])
            self.buf = np.concatenate([self.buf, x])
            if len(self.buf) > self.keep:
                cut = len(self.buf) - self.keep
                self.buf, self.t0 = self.buf[cut:], self.t0 + cut / self.rate

    def block(self, t_end: float, n: int) -> np.ndarray:
        """What was playing during the n samples that end at t_end (zeros where nothing was)."""
        out = np.zeros(n, dtype=np.float32)
        with self._lock:
            if not len(self.buf):
                return out
            i0 = int(round((t_end - n / self.rate - self.t0) * self.rate))
            lo, hi = max(i0, 0), min(i0 + n, len(self.buf))
            if hi > lo:
                out[lo - i0:hi - i0] = self.buf[lo:hi]
        return out

    def playing(self, t: float | None = None, tail: float = 0.6) -> bool:
        """Is something playing, or did it stop only a moment ago (the room still rings)?"""
        t = time.time() if t is None else t
        with self._lock:
            return bool(len(self.buf)) and t < self.end_t + tail

    def clear(self) -> None:
        with self._lock:
            self.buf = np.zeros(0, dtype=np.float32)


class EchoCanceller:
    def __init__(self, block: int = 800, parts: int = 8, mu: float = 1.0):
        self.B, self.P, self.mu = block, parts, mu
        self.reset()

    def reset(self) -> None:
        B, P = self.B, self.P
        self.W = np.zeros((P, B + 1), dtype=np.complex64)
        self.fdl = np.zeros((P, B + 1), dtype=np.complex64)
        self.xprev = np.zeros(B, dtype=np.float32)
        self.res_min = None
        self.frames = 0
        self.erle = 0.0                                   # dB removed, smoothed
        self.frozen = False

    def process(self, d: np.ndarray, x: np.ndarray) -> np.ndarray:
        """d = microphone block, x = what the speakers played during that block (both float32, B samples). Returns d with the echo removed."""
        B = self.B
        xin = np.concatenate([self.xprev, x])
        self.xprev = x.astype(np.float32).copy()
        X = np.fft.rfft(xin).astype(np.complex64)
        self.fdl = np.roll(self.fdl, 1, axis=0)
        self.fdl[0] = X
        xp = float(np.dot(x, x))
        if xp < 1e-7 and not np.any(np.abs(self.fdl[1:]).max(axis=1) > 1e-3):           # nothing playing now or recently: nothing to cancel
            return d
        y = np.fft.irfft((self.W * self.fdl).sum(axis=0))[B:].astype(np.float32)
        e = d - y
        dp, ep = float(np.dot(d, d)) + 1e-12, float(np.dot(e, e)) + 1e-12
        self.frames += 1
        # learning is frozen while you talk over it: the residual jumps far above what it was
        self.res_min = ep if self.res_min is None else min(ep, self.res_min * 1.03)
        self.frozen = self.frames > 30 and ep > 8.0 * max(self.res_min, 1e-9) and ep > 0.3 * dp
        if xp > 1e-7:
            self.erle = 0.95 * self.erle + 0.05 * float(np.clip(10 * np.log10(dp / ep), -10, 40))
        if not self.frozen:
            E = np.fft.rfft(np.concatenate([np.zeros(B, dtype=np.float32), e])).astype(np.complex64)
            power = (np.abs(self.fdl) ** 2).sum(axis=0) + 1e-3 * B
            self.W += (self.mu * np.conj(self.fdl) * E / power).astype(np.complex64)
            for p in range(self.P):                                  # keep each partition a real, causal filter
                w = np.fft.irfft(self.W[p])
                w[B:] = 0.0
                self.W[p] = np.fft.rfft(w).astype(np.complex64)
        return e.astype(np.float32)


class EchoGuard:
    """Voice-loop wrapper: `clean(mic_bytes, t_end)` -> mic bytes with Pakman's own voice taken out. Safe to call when nothing is playing."""

    def __init__(self, parts: int = 8, mu: float = 1.0):
        self.ref = RefTimeline()
        self.parts, self.mu = parts, mu
        self.cancel: EchoCanceller | None = None

    def push_reference(self, pcm: bytes, src_rate: int) -> None:
        self.ref.push(pcm, src_rate)

    @property
    def erle(self) -> float:
        return self.cancel.erle if self.cancel else 0.0

    def active(self) -> bool:
        return self.ref.playing()

    def clean(self, mic: bytes, t_end: float | None = None) -> bytes:
        t_end = time.time() if t_end is None else t_end
        n = len(mic) // 2
        if n < 64 or not self.ref.playing(t_end):
            return mic
        d = np.frombuffer(mic[: n * 2], dtype="<i2").astype(np.float32) / 32768.0
        if self.cancel is None or self.cancel.B != n:
            self.cancel = EchoCanceller(n, self.parts, self.mu)
        e = self.cancel.process(d, self.ref.block(t_end, n))
        return (np.clip(e, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
