"""Speaker verification: Pakman can tell YOUR voice from other voices in the room.

    off     - anyone's voice is treated as yours (the default; nothing changes)
    soft    - your voice does everything; other voices are "guests" who can only do a few harmless things
    strict  - other voices are ignored completely (unless "guest mode" is on, which lets them in as guests)

HOW IT WORKS (all on your PC, no cloud): the audio is cut into 25 ms frames, the loud ones (speech, not silence) are turned into
a small fingerprint of the sound of your voice (MFCC-style cepstral averages and spread, plus your typical pitch). You read six
sentences once (`pacman-ai voice-enroll`); the fingerprint is the average of those, and the "close enough" distance is learned from
how much your own six samples vary. Only those numbers are stored (voiceprint.json in Pakman's data folder, private) - never your audio.

BE REALISTIC ABOUT IT. This is a convenience filter, not security:
  * it's lightweight signal processing, not a neural speaker model; it separates different-sounding voices well and similar voices
    (siblings, same-sex friends with similar pitch) poorly;
  * a cold, a different microphone distance, a noisy room or whispering can make YOU fail (then re-enroll or lower strictness);
  * a recording of your voice, or a good impression, can pass it. Never rely on it to guard anything that matters. What guests may do
    is restricted separately (see GUEST_TOOLS), so a wrong guess costs little.
  * utterances under ~1.2 s of speech can't be judged; those are treated as guests, never as you."""
from __future__ import annotations

import json
import math
import os
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths

RATE = 16000
FRAME = 400                 # 25 ms
HOP = 160                   # 10 ms
NFFT = 512
NMEL = 26
NCEP = 13
MIN_VOICED_FRAMES = 120     # ~1.2 s of actual speech
MAX_FRAMES = 260            # more than this adds time, not information
MIN_ENROLL = 5

# What a non-owner voice may do. Everything else is refused before it runs (registry.call) and the brain isn't consulted,
# so a guest can never reach your memory, files, mail, notes or history.
GUEST_TOOLS = frozenset({"estop.trigger", "system.time", "system.volume", "media.control", "music.control", "math.calc", "math.convert", "math.solve"})
GUEST_SOURCE = "voice_guest"
# Words that must work for ANYONE: stopping is the safe direction.
ALWAYS_OK = re.compile(r"^(?:pac ?man[ ,]+)?(?:emergency stop|stop(?: it| that| talking| everything)?|be quiet|shut up|cancel(?: that)?)[ .!]*$", re.I)

try:                                                  # numpy is optional: 20x faster, but the pure-Python path gives the same numbers
    import numpy as _np
except ImportError:                                   # pragma: no cover - exercised by forcing use_numpy=False in tests
    _np = None


# ---------------------------------------------------------------------------- signal processing
def _mel(f: float) -> float:
    return 2595.0 * math.log10(1.0 + f / 700.0)


def _imel(m: float) -> float:
    return 700.0 * (10 ** (m / 2595.0) - 1.0)


def _filterbank() -> list[list[tuple[int, float]]]:
    """Triangular mel filters as sparse (bin, weight) lists."""
    lo, hi = _mel(80.0), _mel(RATE / 2 - 100)
    pts = [_imel(lo + (hi - lo) * i / (NMEL + 1)) for i in range(NMEL + 2)]
    bins = [int(math.floor((NFFT + 1) * p / RATE)) for p in pts]
    bank = []
    for i in range(1, NMEL + 1):
        a, b, c = bins[i - 1], bins[i], bins[i + 1]
        row = [(k, (k - a) / max(1, b - a)) for k in range(a, b)] + [(k, (c - k) / max(1, c - b)) for k in range(b, c)]
        bank.append([(k, w) for k, w in row if 0 <= k <= NFFT // 2 and w > 0])
    return bank


_BANK = _filterbank()
_WINDOW = [0.54 - 0.46 * math.cos(2 * math.pi * n / (FRAME - 1)) for n in range(FRAME)]
_DCT = [[math.cos(math.pi * q * (m + 0.5) / NMEL) for m in range(NMEL)] for q in range(NCEP)]


def _fft_mag(x: list[float]) -> list[float]:
    """Magnitude spectrum (bins 0..NFFT/2) of a zero-padded frame: iterative radix-2 FFT, no dependencies."""
    n = NFFT
    re_ = list(x) + [0.0] * (n - len(x))
    im = [0.0] * n
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            re_[i], re_[j] = re_[j], re_[i]
    size = 2
    while size <= n:
        ang = -2 * math.pi / size
        wr, wi = math.cos(ang), math.sin(ang)
        for start in range(0, n, size):
            cr, ci = 1.0, 0.0
            half = size // 2
            for k in range(half):
                a, b = start + k, start + k + half
                tr, ti = re_[b] * cr - im[b] * ci, re_[b] * ci + im[b] * cr
                re_[b], im[b] = re_[a] - tr, im[a] - ti
                re_[a], im[a] = re_[a] + tr, im[a] + ti
                cr, ci = cr * wr - ci * wi, cr * wi + ci * wr
        size <<= 1
    return [math.hypot(re_[k], im[k]) for k in range(n // 2 + 1)]


def _pitch(frame: list[float]) -> float | None:
    """Fundamental frequency of one 40 ms frame by autocorrelation (60-400 Hz), or None if it isn't clearly voiced."""
    n = len(frame)
    e0 = sum(v * v for v in frame)
    if e0 <= 0:
        return None
    best, best_lag = 0.0, 0
    for lag in range(RATE // 400, min(RATE // 60, n - 1)):
        s = sum(frame[i] * frame[i + lag] for i in range(0, n - lag))
        r = s / e0
        if r > best:
            best, best_lag = r, lag
    return RATE / best_lag if best >= 0.3 and best_lag else None


def pcm_to_samples(pcm: bytes) -> list[float]:
    n = len(pcm) // 2
    return [v / 32768.0 for v in struct.unpack("<" + "h" * n, pcm[:n * 2])]


def features(pcm: bytes, use_numpy: bool | None = None) -> list | None:
    """The voice fingerprint of one utterance: [mean c1..c12, std c1..c12, log2(median pitch) or None]. None if there's too little speech."""
    x = pcm_to_samples(pcm)
    if len(x) < FRAME * 2:
        return None
    pre = [x[0]] + [x[i] - 0.97 * x[i - 1] for i in range(1, len(x))]
    starts = list(range(0, len(pre) - FRAME, HOP))
    energy = [sum(v * v for v in pre[s:s + FRAME]) for s in starts]
    if not energy:
        return None
    ranked = sorted(energy)
    floor = max(ranked[int(len(ranked) * 0.45)], ranked[-1] * 0.02, 1e-9)       # drop silence and low-level room noise
    voiced = [s for s, e in zip(starts, energy) if e >= floor]
    if len(voiced) < MIN_VOICED_FRAMES:
        return None
    if len(voiced) > MAX_FRAMES:                                                  # spread the sample evenly across the utterance
        step = len(voiced) / MAX_FRAMES
        voiced = [voiced[int(i * step)] for i in range(MAX_FRAMES)]
    ceps = _cepstra(pre, voiced, (use_numpy is not False) and _np is not None)
    cols = list(zip(*ceps))[1:NCEP]                                               # c1..c12 (c0 is just loudness)
    means = [sum(c) / len(c) for c in cols]
    stds = [math.sqrt(sum((v - m) ** 2 for v in c) / len(c)) for c, m in zip(cols, means)]
    pitches = []
    for s in voiced[::max(1, len(voiced) // 40)]:
        p = _pitch(x[s:s + 640])
        if p:
            pitches.append(p)
    pitch = math.log2(sorted(pitches)[len(pitches) // 2]) if len(pitches) >= 3 else None
    return means + stds + [pitch]


def _cepstra(pre: list[float], voiced: list[int], fast: bool) -> list[list[float]]:
    if fast:
        arr = _np.array(pre, dtype=float)
        idx = _np.array(voiced)[:, None] + _np.arange(FRAME)[None, :]
        spec = _np.abs(_np.fft.rfft(arr[idx] * _np.array(_WINDOW), NFFT, axis=1))
        fb = _np.zeros((NMEL, NFFT // 2 + 1))
        for i, row in enumerate(_BANK):
            for k, w in row:
                fb[i, k] = w
        logmel = _np.log(spec ** 2 @ fb.T + 1e-10)
        return (logmel @ _np.array(_DCT).T).tolist()
    out = []
    for s in voiced:
        mag = _fft_mag([pre[s + n] * _WINDOW[n] for n in range(FRAME)])
        logmel = [math.log(sum(w * mag[k] ** 2 for k, w in row) + 1e-10) for row in _BANK]
        out.append([sum(c * m for c, m in zip(basis, logmel)) for basis in _DCT])
    return out


# ---------------------------------------------------------------------------- the stored voiceprint
@dataclass
class Verdict:
    ok: bool
    ratio: float                 # distance / threshold: below 1.0 passes; 0.5 is a confident match, 3.0 is clearly someone else
    distance: float
    threshold: float

    def text(self) -> str:
        return (f"{'matches you' if self.ok else 'does not match you'} (distance {self.distance:.2f}, limit {self.threshold:.2f}, "
                f"score {self.ratio:.2f} - under 1.00 passes)")


@dataclass
class EnrollReport:
    used: int
    rejected: int
    threshold: float
    spread: float
    warnings: list[str] = field(default_factory=list)


PITCH_WEIGHT = 4.0          # pitch is the most telling single number, so it counts as much as four tone dimensions


def _dist(a: list, b: list, var: list[float]) -> float:
    """Variance-weighted distance over the dimensions both fingerprints have (the pitch dimension may be missing).
    About 1.0 for a typical sample of the enrolled voice; several times that for a different voice."""
    tot, wsum = 0.0, 0.0
    last = len(var) - 1
    for i, (x, y, v) in enumerate(zip(a, b, var)):
        if x is None or y is None:
            continue
        w = PITCH_WEIGHT if i == last else 1.0
        tot += w * (x - y) ** 2 / v
        wsum += w
    return math.sqrt(tot / wsum) if wsum else float("inf")


def _centroid(vecs: list[list]) -> list:
    out = []
    for col in zip(*vecs):
        vals = [v for v in col if v is not None]
        out.append(sum(vals) / len(vals) if vals else None)
    return out


class VoicePrint:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.file("voiceprint.json")
        self._data: dict | None = None

    # ---- storage
    def _load(self) -> dict | None:
        if self._data is None:
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self._data = d if d.get("version") == 1 and d.get("samples") else None
            except (OSError, ValueError):
                self._data = None
        return self._data

    def enrolled(self) -> bool:
        return self._load() is not None

    def info(self) -> dict | None:
        d = self._load()
        return {"samples": len(d["samples"]), "created": d["created"], "threshold": d["threshold"]} if d else None

    def clear(self) -> bool:
        had = self.path.exists()
        try:
            self.path.unlink()
        except OSError:
            pass
        self._data = None
        return had

    def _save(self, d: dict) -> None:
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f)
        self._data = d

    # ---- learning your voice
    @staticmethod
    def _model(samples: list[list]) -> tuple[list, list[float], float, float]:
        cen = _centroid(samples)
        dims = len(cen)
        var = []
        for i in range(dims):
            vals = [s[i] for s in samples if s[i] is not None]
            if len(vals) >= 2:
                m = sum(vals) / len(vals)
                sv = sum((v - m) ** 2 for v in vals) / (len(vals) - 1)
            else:
                sv = 0.0
            scale = abs(cen[i]) if cen[i] is not None else 1.0
            prior = (0.10 * scale + 0.10) ** 2                         # six samples under-estimate your natural variation: shrink toward a sane prior
            n = max(1, len(vals))
            var.append(((n - 1) * sv + 2.0 * prior) / (n - 1 + 2.0))
        loo = []
        for i in range(len(samples)):
            rest = samples[:i] + samples[i + 1:]
            loo.append(_dist(samples[i], _centroid(rest), var))
        spread = sum(loo) / len(loo)
        thr = max(max(loo) * 1.5, 1.2)
        return cen, var, thr, spread

    def enroll(self, utterances: list[bytes], use_numpy: bool | None = None) -> EnrollReport:
        feats, rejected = [], 0
        for u in utterances:
            f = features(u, use_numpy)
            if f is None:
                rejected += 1
            else:
                feats.append(f)
        if len(feats) < MIN_ENROLL:
            raise ValueError(f"I need at least {MIN_ENROLL} clear sentences ({len(feats)} were usable, {rejected} too quiet or short). "
                             "Speak a little louder, closer to the microphone, and for 3+ seconds each.")
        cen, var, thr, spread = self._model(feats)
        warns = []
        if sum(1 for f in feats if f[-1] is None) > len(feats) // 2:
            warns.append("I couldn't hear a steady pitch in most samples (whispering or heavy noise?). It will rely on tone only, so it will be less sure.")
        if spread > 2.0:
            warns.append("Your six samples varied a lot (different distance from the mic, or background noise). Re-enrolling in a quiet room works better.")
        self._save({"version": 1, "created": time.time(), "samples": feats, "centroid": cen, "var": var, "threshold": thr})
        return EnrollReport(len(feats), rejected, thr, spread, warns)

    # ---- checking a voice
    def verify(self, pcm: bytes, strictness: float = 1.0, use_numpy: bool | None = None) -> Verdict | None:
        """None = not enough speech to judge (or no voiceprint). strictness > 1 = pickier, < 1 = more forgiving."""
        d = self._load()
        if not d:
            return None
        f = features(pcm, use_numpy)
        if f is None:
            return None
        dist = _dist(f, d["centroid"], d["var"])
        thr = d["threshold"] / max(0.3, min(float(strictness), 3.0))
        return Verdict(dist <= thr, dist / thr if thr else 99.0, dist, thr)


ADAPT_MAX_RATIO = 0.65      # only learn from sentences that match you comfortably (a stranger scores 2+; a typical sentence of yours 0.5-0.9)
ADAPT_KEEP = 30             # rolling window of recent confident sentences
ADAPT_MAX_DRIFT = 0.6       # the adapted centre may never wander further than this from where you enrolled


def _adapt(self, pcm: bytes, use_numpy: bool | None = None) -> bool:
    """Slowly follow your voice as it changes (a cold, a new mic, the time of day). Safe by construction:
      * only a sentence that already matches you with ratio < 0.5 is used, so a stranger or a recording that barely passes can't teach it;
      * the acceptance LIMIT never changes, only the centre moves, and never more than ADAPT_MAX_DRIFT from your original enrolment;
      * the original six sentences always stay in the average; only the newest 30 adapted ones are kept.
    Returns True if it learned from this sentence."""
    d = self._load()
    if not d:
        return False
    v = self.verify(pcm, 1.0, use_numpy)
    if v is None or not v.ok or v.ratio >= ADAPT_MAX_RATIO:
        return False
    f = features(pcm, use_numpy)
    adapted = (d.get("adapted") or [])[-(ADAPT_KEEP - 1):] + [f]
    base_centre = d.get("base_centroid") or d["centroid"]
    centre = _centroid(list(d["samples"]) + adapted)
    if _dist(centre, base_centre, d["var"]) > ADAPT_MAX_DRIFT:
        return False
    d = dict(d, adapted=adapted, centroid=centre, base_centroid=base_centre)
    self._save(d)
    return True


VoicePrint.adapt = _adapt


def capture_pcm(read, max_secs: float = 8.0, silence_secs: float = 0.9, speech_peak: int = 1500, now=time.time) -> bytes:
    """Record one spoken sentence: wait for speech, then stop after a short silence. `read()` returns raw 16-bit audio ('' = ended)."""
    buf = bytearray()
    start = now()
    spoke, last = False, start
    while now() - start < max_secs:
        data = read()
        if not data:
            break
        n = len(data) // 2
        peak = max((abs(v) for v in struct.unpack("<" + "h" * n, data[:n * 2])), default=0) if n else 0
        if peak >= speech_peak:
            spoke, last = True, now()
        if spoke:
            buf += data
            if now() - last >= silence_secs:
                break
    return bytes(buf)


ENROLL_SENTENCES = [
    "The quick brown fox jumps over the lazy dog near the old river bridge.",
    "Please open my notes, play some music, and remind me about tomorrow's meeting.",
    "Seven blue balloons floated slowly above the quiet green valley this morning.",
    "I would like to know what the weather will be like when I leave the house.",
    "Every Thursday evening we cook dinner together and talk about the week ahead.",
    "Could you check my schedule and tell me what is coming up later today.",
]


def classify(vp: VoicePrint | None, mode: str, strictness: float, pcm: bytes, text: str, guest_on: bool = False) -> tuple[str, str]:
    """Decide who is speaking and what to do with the request. Returns (who, why) where who is one of:
        'owner'  - run it normally
        'guest'  - run it with guest limits only
        'ignore' - pretend nothing was heard
    Pure and unit-tested; the voice loop only calls this and obeys."""
    mode = (mode or "off").lower()
    if mode not in ("soft", "strict") or vp is None:
        return "owner", "speaker check is off"
    if not vp.enrolled():
        return "owner", "no voiceprint enrolled yet (pacman-ai voice-enroll)"
    v = vp.verify(pcm, strictness)
    if v is not None and v.ok:
        return "owner", v.text()
    if ALWAYS_OK.match((text or "").strip()):
        return "guest", "a stop request is always allowed"
    why = "too little speech to judge" if v is None else v.text()
    if v is None or mode == "soft" or guest_on:
        return "guest", why
    return "ignore", why
