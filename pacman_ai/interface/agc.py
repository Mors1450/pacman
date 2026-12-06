"""Automatic gain for a quiet microphone. Many laptop and headset mics are set so low that speech recognition hears "he" instead of "hello".
This raises the level to a healthy speaking volume, slowly (so it doesn't pump), never so far that background noise becomes loud, and backs
off at once if you are loud. A mic that is already loud is left alone (gain stays 1.0)."""
from __future__ import annotations

import array
import math


class MicGain:
    def __init__(self, target_rms: int = 3500, max_gain: float = 12.0, noise_ceiling: int = 700):
        self.target, self.max_gain, self.noise_ceiling = target_rms, max_gain, noise_ceiling
        self.gain = 1.0
        self.noise = 200.0            # quietest recent level (the room)
        self.voice = 0.0              # recent speech level (slow decay)

    @staticmethod
    def rms(samples) -> float:
        n = len(samples)
        return math.sqrt(sum(s * s for s in samples) / n) if n else 0.0

    def apply(self, data: bytes) -> bytes:
        n = len(data) // 2
        if n < 32:
            return data
        a = array.array("h")
        a.frombytes(data[: n * 2])
        level = self.rms(a)                                     # level BEFORE gain: what the microphone really delivers
        self.noise = min(level, self.noise * 1.002 + 0.05) if level > 0 else self.noise
        if level > max(self.noise * 2.5, 250):                  # something that is clearly above the room: speech
            self.voice = max(level, self.voice * 0.998)
        want = 1.0
        if self.voice > 0:
            want = self.target / self.voice
        want = max(1.0, min(self.max_gain, want, self.noise_ceiling / max(self.noise, 1.0)))
        if want < self.gain:
            self.gain = max(want, self.gain * 0.7)                 # too loud: come down fast
        else:
            self.gain = min(want, self.gain * 1.015)               # too quiet: go up slowly
        if self.gain < 1.05:
            return data
        g = self.gain
        out = array.array("h", (max(-32768, min(32767, int(s * g))) for s in a))
        return out.tobytes()
