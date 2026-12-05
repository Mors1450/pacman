"""A mood HINT from how you sound - local, opt-in, and honest about its limits.

What it does: measure loudness, speaking speed and pitch of each thing you say, compare them to YOUR OWN usual (a baseline it learns over
your first ~20 requests), and add a few cues from the words ("ugh", "I already told you", saying the same thing twice). It answers with
one of: neutral, tense (louder/faster/higher than usual or frustrated words), low (quieter/slower/flatter than usual or tired words), upbeat.

What it can NOT do: tell anger from excitement (both are loud and fast), or read your mind. So it is only ever used to adjust TONE - shorter
answers, no jokes, a gentler voice - never to decide what actions to take. Only the label is stored (14 days), never audio. Off switch: `mood.enabled`."""
from __future__ import annotations

import array
import math
import re
import time
from dataclasses import dataclass, field

FRAME = 480                      # 30 ms at 16 kHz
MIN_BASELINE = 15

FRUSTRATED = re.compile(r"(?i)\b(ugh+|argh+|damn(?:it)?|dammit|wtf|for (?:god'?s|crying out loud)|this is (?:stupid|useless|ridiculous|annoying|broken)|"
                        r"you(?:'re| are) (?:useless|stupid|terrible|dumb|hopeless)|i (?:already )?(?:said|told you|asked)|not what i (?:asked|said|meant|wanted)|"
                        r"why (?:won'?t|can'?t|doesn'?t|isn'?t) (?:you|it)|come on|seriously|for the (?:last|\w+) time|still (?:not|broken|wrong)|"
                        r"what the (?:hell|heck)|so annoying|fed up|sick of)\b")
TIRED = re.compile(r"(?i)\b(i'?m (?:so |really |very )?(?:tired|exhausted|drained|burn(?:ed|t) out|sleepy|wiped)|long day|can'?t (?:focus|concentrate|think)|i give up|no energy|rough day)\b")
HAPPY = re.compile(r"(?i)\b(awesome|amazing|perfect|love it|nice(?: one| work)?|great job|well done|brilliant|that'?s great|excellent|yes+!|woo+|finally)\b")


def _samples(pcm: bytes):
    n = len(pcm) // 2
    a = array.array("h")
    a.frombytes(pcm[:n * 2])
    return a


def features(pcm: bytes, text: str = "", rate: int = 16000) -> dict:
    """Loudness, speed and pitch of one utterance (16-bit mono PCM). Pure Python (numpy is used for pitch if it happens to be installed)."""
    a = _samples(pcm)
    if len(a) < FRAME * 4:
        return {}
    frames = [a[i:i + FRAME] for i in range(0, len(a) - FRAME + 1, FRAME)]
    rms = [math.sqrt(sum(x * x for x in f) / len(f)) for f in frames]
    peak = max(rms) if rms else 0.0
    floor = sorted(rms)[max(0, len(rms) // 10)]                  # the room's noise level (10th percentile)
    thresh = max(peak * 0.3, 120.0) if floor > 0.5 * peak else max(floor * 2.2, peak * 0.12, 120.0)
    voiced = [i for i, r in enumerate(rms) if r >= thresh]
    if len(voiced) < 4:
        return {}
    v_rms = [rms[i] for i in voiced]
    secs = len(frames) * FRAME / rate
    voiced_secs = len(voiced) * FRAME / rate
    words = len(re.findall(r"[a-z0-9']+", (text or "").lower()))
    # bursts: how often loudness jumps by >2x between neighbouring voiced frames (clipped, forceful speech)
    jumps = sum(1 for i in range(1, len(voiced)) if voiced[i] == voiced[i - 1] + 1 and rms[voiced[i]] > 2.0 * max(rms[voiced[i - 1]], 1.0))
    pitches = _pitches([frames[i] for i in voiced], rate)
    f = {"rms": sum(v_rms) / len(v_rms), "peak": peak, "secs": secs, "voiced_secs": voiced_secs,
         "rate": (words / voiced_secs) if (words and voiced_secs > 0.3) else 0.0, "jumps": jumps / max(1, len(voiced))}
    if len(pitches) >= 5:
        mean = sum(pitches) / len(pitches)
        f["pitch"] = mean
        f["pitch_var"] = math.sqrt(sum((p - mean) ** 2 for p in pitches) / len(pitches)) / mean
    return f


def _pitches(frames, rate: int, limit: int = 40) -> list[float]:
    """Fundamental frequency per voiced frame by autocorrelation (50-400 Hz). Samples at most `limit` frames to keep it cheap."""
    if len(frames) > limit:
        step = len(frames) / limit
        frames = [frames[int(i * step)] for i in range(limit)]
    lo, hi = rate // 400, rate // 50
    out = []
    try:
        import numpy as np
        for f in frames:
            x = np.asarray(f, dtype="float64")
            x -= x.mean()
            if not x.any():
                continue
            ac = np.correlate(x, x, "full")[len(x) - 1:]
            seg = ac[lo:min(hi, len(ac) - 1)]
            if not len(seg) or ac[0] <= 0:
                continue
            k = int(seg.argmax()) + lo
            if ac[k] / ac[0] > 0.3:
                out.append(rate / k)
        return out
    except ImportError:
        pass
    for f in frames:
        x = [float(v) for v in f[::2]]                       # 8 kHz is plenty for pitch
        m = sum(x) / len(x)
        x = [v - m for v in x]
        e0 = sum(v * v for v in x)
        if e0 <= 0:
            continue
        best, best_k = 0.0, 0
        for k in range(rate // 2 // 400, min(rate // 2 // 50, len(x) - 1)):
            c = sum(x[i] * x[i + k] for i in range(len(x) - k))
            if c > best:
                best, best_k = c, k
        if best_k and best / e0 > 0.3:
            out.append((rate / 2) / best_k)
    return out


@dataclass
class Reading:
    label: str = "neutral"             # neutral | tense | low | upbeat
    confidence: float = 0.0
    reasons: list[str] = field(default_factory=list)
    ts: float = 0.0
    learning: bool = False             # still building your baseline


class Mood:
    KEYS = ("rms", "rate", "pitch", "pitch_var", "jumps")

    def __init__(self, db, cfg, now=time.time):
        self.db, self.cfg, self.now = db, cfg, now
        self.current_reading = Reading()
        self._recent: list[tuple[float, str]] = []          # (ts, normalised text) for repeat detection
        db.script("""CREATE TABLE IF NOT EXISTS mood_base(k TEXT PRIMARY KEY, n INTEGER, mean REAL, m2 REAL);
                     CREATE TABLE IF NOT EXISTS mood_log(id INTEGER PRIMARY KEY, ts REAL, label TEXT, conf REAL);""")

    def enabled(self) -> bool:
        return bool(self.cfg.get("mood.enabled", True))

    # ---- baseline (Welford running mean/variance per feature)
    def _stat(self, k: str):
        r = self.db.one("SELECT n, mean, m2 FROM mood_base WHERE k=?", (k,))
        return (r["n"], r["mean"], r["m2"]) if r else (0, 0.0, 0.0)

    def _learn(self, feats: dict) -> None:
        for k in self.KEYS:
            if k not in feats or feats[k] <= 0 and k != "jumps":
                continue
            n, mean, m2 = self._stat(k)
            n += 1
            d = feats[k] - mean
            mean += d / n
            m2 += d * (feats[k] - mean)
            if n > 400:                                   # keep it adaptive: slowly forget the distant past
                m2 *= 0.99
                n = 400
            self.db.run("INSERT INTO mood_base(k,n,mean,m2) VALUES(?,?,?,?) ON CONFLICT(k) DO UPDATE SET n=?, mean=?, m2=?", (k, n, mean, m2, n, mean, m2))

    def baseline_count(self) -> int:
        return self._stat("rms")[0]

    def z(self, k: str, v: float) -> float | None:
        n, mean, m2 = self._stat(k)
        if n < MIN_BASELINE:
            return None
        sd = math.sqrt(m2 / max(1, n - 1))
        floor = {"rms": 0.12 * mean, "rate": 0.15 * mean, "pitch": 0.05 * mean, "pitch_var": 0.2 * mean, "jumps": 0.05}.get(k, 1e-6)
        return (v - mean) / max(sd, floor, 1e-6)

    # ---- reading one utterance
    def repeated(self, text: str) -> bool:
        key = re.sub(r"[^a-z0-9 ]+", "", (text or "").lower()).strip()
        t = self.now()
        self._recent = [(ts, k) for ts, k in self._recent if t - ts < 120][-12:]
        again = bool(key) and len(key) > 3 and any(k == key for _, k in self._recent)
        if key:
            self._recent.append((t, key))
        return again

    def hear(self, text: str, feats: dict | None = None) -> Reading:
        """Update the running mood from one utterance (text always; audio features when available)."""
        if not self.enabled():
            return self.current_reading
        feats = feats or {}
        reasons: list[str] = []
        score = 0.0
        learning = False
        if feats:
            zs = {k: self.z(k, feats[k]) for k in ("rms", "rate", "pitch", "pitch_var", "jumps") if k in feats and feats[k] is not None}
            if all(v is None for v in zs.values()):
                learning = True
            else:
                zr, zrate, zp, zpv, zj = (zs.get(k) or 0.0 for k in ("rms", "rate", "pitch", "pitch_var", "jumps"))
                score = 0.45 * zr + 0.25 * zrate + 0.15 * zp + 0.10 * zpv + 0.05 * zj
                hi = sum(1 for z in (zr, zrate, zp, zpv) if z > 1.0)
                lo = sum(1 for z in (zr, zrate, zp, zpv) if z < -1.0)
                if hi < 2 and lo < 2:                       # one odd number (a louder mic, a cough) is not a mood: it takes two signs
                    score = 0.0
                if zr > 1.0:
                    reasons.append("louder than usual")
                elif zr < -1.0:
                    reasons.append("quieter than usual")
                if zrate > 1.0:
                    reasons.append("faster than usual")
                elif zrate < -1.0:
                    reasons.append("slower than usual")
                if zp > 1.2:
                    reasons.append("higher pitched than usual")
                elif zp < -1.2:
                    reasons.append("lower and flatter than usual")
            if not (self.cfg.get("mood.baseline_frozen", False)):
                self._learn(feats)
        words = 0.0
        if FRUSTRATED.search(text or ""):
            words += 1.6
            reasons.append("frustrated words")
        if TIRED.search(text or ""):
            words -= 1.6
            reasons.append("tired words")
        if self.repeated(text):
            words += 0.9
            reasons.append("you repeated yourself")
        happy = bool(HAPPY.search(text or ""))
        total = score + words
        if total >= 1.1:
            label, conf = "tense", min(1.0, total / 2.6)
        elif total <= -1.1:
            label, conf = "low", min(1.0, -total / 2.6)
        elif happy and total > -0.4:
            label, conf = "upbeat", 0.6
            reasons.append("happy words")
        else:
            label, conf = "neutral", min(1.0, 1.0 - abs(total) / 1.1) if not learning else 0.0
        # a tense reading needs real evidence: loudness alone (e.g. a different mic gain) is not enough
        if label == "tense" and not words and not (score >= 1.5):
            label, conf = "neutral", 0.3
        # blend with the previous reading so one odd sentence doesn't flip the tone
        prev = self.current_reading
        age = self.now() - prev.ts if prev.ts else 1e9
        if prev.label == label and age < 600:
            conf = min(1.0, max(conf, prev.confidence * 0.7) + 0.15)
        elif prev.label in ("tense", "low") and label == "neutral" and age < 300:
            conf, reasons = prev.confidence * 0.5, reasons + ["settling"]
            label = prev.label if conf >= 0.4 else "neutral"
        self.current_reading = Reading(label, round(conf, 2), reasons, self.now(), learning)
        if label != "neutral" or reasons:
            self.db.run("INSERT INTO mood_log(ts,label,conf) VALUES(?,?,?)", (self.now(), label, conf))
            self.db.run("DELETE FROM mood_log WHERE ts<?", (self.now() - 14 * 86400,))
        return self.current_reading

    def current(self) -> tuple[str, float]:
        """The mood to act on right now: it fades after 10 minutes of not hearing from you."""
        r = self.current_reading
        if not self.enabled() or not r.ts or self.now() - r.ts > 600:
            return "neutral", 0.0
        return r.label, r.confidence

    # ---- reporting
    def status(self) -> str:
        if not self.enabled():
            return "Mood hints are off (turn on: mood.enabled)."
        n = self.baseline_count()
        r = self.current_reading
        if n < MIN_BASELINE:
            base = f"Still learning your normal voice ({n}/{MIN_BASELINE} requests) - until then I only go by your words."
        else:
            base = "I know your normal voice."
        label, conf = self.current()
        if label == "neutral":
            now_txt = "You sound normal right now."
        else:
            now_txt = f"You sound {label} (confidence {conf:.0%}): " + ", ".join(r.reasons or ["from your words"]) + "."
        return f"{now_txt} {base} This is a rough hint from tone and words, used only to adjust how I talk - it can be wrong."

    def report(self, days: int = 7) -> str:
        rows = self.db.query("SELECT ts,label FROM mood_log WHERE ts>? AND label!='neutral'", (self.now() - days * 86400,))
        if not rows:
            return f"Nothing notable in your tone over the last {days} days."
        by = {}
        for r in rows:
            part = ("morning" if 5 <= time.localtime(r["ts"]).tm_hour < 12 else "afternoon" if time.localtime(r["ts"]).tm_hour < 17
                    else "evening" if time.localtime(r["ts"]).tm_hour < 22 else "night")
            by.setdefault((r["label"], part), 0)
            by[(r["label"], part)] += 1
        top = sorted(by.items(), key=lambda kv: -kv[1])[:3]
        bits = [f"{n} {lab} moments in the {part}" for (lab, part), n in top]
        return f"Last {days} days: " + "; ".join(bits) + ". (A rough hint only.)"

    def forget(self) -> str:
        n = self.db.run("DELETE FROM mood_log")
        self.db.run("DELETE FROM mood_base")
        self.current_reading = Reading()
        return f"Forgot my notes on your tone ({n} entries) and your voice baseline."
