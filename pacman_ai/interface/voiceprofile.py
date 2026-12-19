"""Pakman's voice identity: a British English default, delivery profiles, and text made ready to be spoken.

Pure functions (no audio, no Windows calls) so every rule is unit-tested; interface/voice.py applies them.

Identity. Pakman speaks British English by default: the bundled Piper voice `en_GB-alan-medium` (calm British male). If that
voice is missing or another engine/accent ends up speaking, voice_status() says so in plain words - the accent never changes
silently - and the Voice page lets the owner pick another voice. A voice's accent comes from its own settings file
(`language.code`), not from guessing.

Delivery. One person, several moods: normal, professional, casual, analytical, urgent, reassuring. A profile only nudges pace,
pauses, loudness and (Piper) expressiveness around the voice's own defaults - it never swaps the voice, so Pakman sounds like
the same assistant every time. 'auto' picks a profile from what is being said; the owner can fix one in Settings.

Speakable text. Dates in British order (18 December 2026), 'per cent', units and versions read as words, common technical
acronyms spelled out, and the owner's own pronunciation dictionary (word -> how to say it) applied last."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

DEFAULT_VOICE = "en_GB-alan-medium"
DEFAULT_ACCENT = "en_GB"
ACCENTS = {"en_GB": "British English", "en_US": "American English", "en_AU": "Australian English", "en_IE": "Irish English"}
BRITISH_VOICES = {                                           # Piper voices with British/UK English accents (voicepack.CATALOG has the downloads)
    "en_GB-alan-medium": "Alan - calm British male (default)",
    "en_GB-northern_english_male-medium": "Northern English male",
    "en_GB-alba-medium": "Alba - Scottish English female",
    "en_GB-cori-high": "Cori - British female, high quality",
    "en_GB-jenny_dioco-medium": "Jenny - British female",
}


@dataclass(frozen=True)
class Delivery:
    name: str
    speed: float = 1.0          # x the user's speed
    pause: float = 1.0          # x the user's pause between sentences
    volume: float = 1.0         # x the user's volume
    expressive: float = 1.0     # x the voice's noise_scale (Piper): lower = steadier, higher = livelier
    label: str = ""


PROFILES = {
    "normal": Delivery("normal", 1.0, 1.0, 1.0, 1.0, "Composed, natural assistant"),
    "professional": Delivery("professional", 0.97, 1.15, 1.0, 0.85, "Precise and formal"),
    "casual": Delivery("casual", 1.05, 0.85, 1.0, 1.12, "Relaxed and conversational"),
    "analytical": Delivery("analytical", 0.94, 1.3, 1.0, 0.9, "Measured and explanatory"),
    "urgent": Delivery("urgent", 1.12, 0.55, 1.0, 0.95, "Concise and direct"),
    "reassuring": Delivery("reassuring", 0.92, 1.25, 0.9, 0.85, "Calm and supportive"),
}

_URGENT = re.compile(r"(?i)\b(warning|alert|critical|danger|immediately|right now|urgent|emergency|stop now|failed|attack|malware)\b")
_REASSURE = re.compile(r"(?i)\b(don't worry|do not worry|no problem|it's (?:all )?(?:ok|okay|fine)|that's fine|you're safe|nothing to worry|"
                       r"it happens|take your time|i'm sorry|sorry about)\b")
_ANALYSE = re.compile(r"(?i)\b(because|therefore|however|first(?:ly)?|second(?:ly)?|in summary|which means|the reason|on the other hand|compared)\b")
_CASUAL = re.compile(r"(?i)^(hi|hey|hello|morning|good (?:morning|afternoon|evening)|cheers|nice|great|cool|sure|no worries|ha+)\b")


def choose(text: str, setting: str = "auto", hint: str = "") -> Delivery:
    """The delivery for one thing Pakman says. A fixed setting wins; then the caller's hint (e.g. alerts -> urgent); then the words."""
    setting = (setting or "auto").strip().lower()
    if setting in PROFILES:
        return PROFILES[setting]
    hint = (hint or "").strip().lower()
    if hint in PROFILES:
        return PROFILES[hint]
    t = str(text or "").strip()
    if _URGENT.search(t) and len(t) < 140:                     # an alert is short; a long explanation that mentions 'failed' is not
        return PROFILES["urgent"]
    if _REASSURE.search(t):
        return PROFILES["reassuring"]
    if len(t) > 160 and len(_ANALYSE.findall(t)) >= 2:
        return PROFILES["analytical"]
    if _CASUAL.search(t) and len(t) < 90:
        return PROFILES["casual"]
    return PROFILES["normal"]


# ------------------------------------------------------------------ which voice, which accent
def voice_id(model_path: str) -> str:
    return os.path.basename(str(model_path or ""))[:-5] if str(model_path or "").endswith(".onnx") else os.path.basename(str(model_path or ""))


def voice_locale(model_path: str) -> str:
    """'en_GB' etc. from the voice's own settings file; falls back to the standard Piper file name ('en_GB-alan-medium')."""
    try:
        with open(str(model_path) + ".json", encoding="utf-8") as f:
            code = (json.load(f).get("language") or {}).get("code") or ""
        if re.fullmatch(r"[a-z]{2}_[A-Z]{2}", code):
            return code
    except (OSError, ValueError, AttributeError):
        pass
    m = re.match(r"([a-z]{2}_[A-Z]{2})-", voice_id(model_path))
    return m.group(1) if m else ""


def voice_inference(model_path: str) -> dict:
    """The voice's own default noise_scale / noise_w / length_scale (from its settings file)."""
    try:
        with open(str(model_path) + ".json", encoding="utf-8") as f:
            inf = json.load(f).get("inference") or {}
        return {k: float(inf[k]) for k in ("noise_scale", "noise_w", "length_scale") if k in inf}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def rank(model_paths: list[str], default_voice: str = DEFAULT_VOICE, accent: str = DEFAULT_ACCENT) -> list[str]:
    """Installed voices in the order Pakman prefers them when the owner hasn't chosen one: the default British voice, then other
    voices with the wanted accent (higher quality first), then the rest."""
    q = {"high": 0, "medium": 1, "low": 2, "x_low": 3}

    def key(p):
        vid = voice_id(p)
        quality = vid.rsplit("-", 1)[-1] if "-" in vid else ""
        return (0 if vid == default_voice else 1 if voice_locale(p) == accent else 2, q.get(quality, 4), vid)
    return sorted(model_paths, key=key)


def describe_choice(engine: str, model_path: str | None, chose: bool, default_voice: str = DEFAULT_VOICE, accent: str = DEFAULT_ACCENT,
                    sapi_culture: str = "", sapi_name: str = "") -> dict:
    """What is speaking and whether that is the British default - for the Voice page and the 'fallback' notice."""
    want = ACCENTS.get(accent, accent)
    if engine == "piper" and model_path:
        loc, vid = voice_locale(model_path), voice_id(model_path)
        ok = loc == accent
        why = "" if ok else (f"You chose {vid} ({ACCENTS.get(loc, loc or 'unknown accent')})." if chose else
                             f"The {want} voice {default_voice} isn't installed, so {vid} ({ACCENTS.get(loc, loc or 'unknown accent')}) is speaking. "
                             "Install it or pick another voice in Settings > Voice.")
        return {"engine": "piper", "voice": vid, "accent": loc, "accent_name": ACCENTS.get(loc, loc), "british": loc == "en_GB",
                "is_default": vid == default_voice, "fallback": "" if ok or chose else why, "note": why if chose and not ok else ""}
    loc = (sapi_culture or "").replace("-", "_")
    ok = loc == accent
    why = "" if ok else (f"Using the Windows voice{(' ' + sapi_name) if sapi_name else ''} ({ACCENTS.get(loc, loc or 'unknown accent')}): "
                         f"no {want} Piper voice is available" + (" and Windows has no " + want + " voice installed." if loc and not ok else "."))
    return {"engine": "sapi", "voice": sapi_name or "Windows default", "accent": loc, "accent_name": ACCENTS.get(loc, loc or "unknown"),
            "british": loc == "en_GB", "is_default": False, "fallback": why, "note": ""}


# ------------------------------------------------------------------ text that sounds right
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
ACRONYMS = {"GPU": "G P U", "CPU": "C P U", "PC": "P C", "USB": "U S B", "AI": "A I", "API": "A P I", "URL": "U R L", "UI": "U I",
            "OS": "O S", "PDF": "P D F", "HTML": "H T M L", "CSS": "C S S", "SSD": "S S D", "HDD": "H D D", "VPN": "V P N",
            "DNS": "D N S", "IP": "I P", "TTS": "T T S", "STT": "S T T", "UAC": "U A C", "UIA": "U I A", "CI": "C I", "PR": "P R",
            "SQL": "S Q L", "JSON": "Jason", "GUI": "gooey", "LLM": "L L M", "SMS": "S M S", "HDMI": "H D M I", "MP3": "M P 3",
            "MP4": "M P 4", "ID": "I D", "IDs": "I Ds", "BIOS": "bye-oss", "SSH": "S S H", "FAQ": "F A Q"}
UNITS = {"KB": "kilobytes", "MB": "megabytes", "GB": "gigabytes", "TB": "terabytes", "Kbps": "kilobits per second",
         "Mbps": "megabits per second", "Gbps": "gigabits per second", "GHz": "gigahertz", "MHz": "megahertz", "kHz": "kilohertz",
         "Hz": "hertz", "ms": "milliseconds", "°C": "degrees Celsius", "°F": "degrees Fahrenheit", "km": "kilometres", "kg": "kilograms",
         "mph": "miles per hour", "W": "watts"}
ABBREV = [(r"\be\.g\.", "for example"), (r"\bi\.e\.", "that is"), (r"\betc\.", "et cetera"), (r"\bvs\.?(?=\s)", "versus"),
          (r"\bapprox\.", "approximately"), (r"\bmins?\b(?=[\s.,;!?]|$)", "minutes"), (r"\bsecs?\b(?=[\s.,;!?]|$)", "seconds")]


def _date(m) -> str:
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return m.group(0)
    return f"{d} {MONTHS[mo - 1]} {y}"


def _range(m) -> str:
    a, b = m.group(1), m.group(2)
    return f"{a} to {b}" if len(a) == len(b) and int(b) > int(a) else m.group(0)       # '12-345' is a code, not a range


def load_lexicon(raw) -> dict[str, str]:
    """The owner's pronunciation dictionary from settings: a dict, or text lines 'word = how to say it'. Bounded and cleaned."""
    out: dict[str, str] = {}
    items = raw.items() if isinstance(raw, dict) else (
        (ln.split("=", 1)[0], ln.split("=", 1)[1]) for ln in str(raw or "").splitlines() if "=" in ln)
    for k, v in items:
        k, v = str(k).strip()[:60], str(v).strip()[:80]
        if k and v and not re.search(r"[<>{}\\]", k + v):
            out[k] = v
        if len(out) >= 200:
            break
    return out


def speakable(text: str, lexicon: dict | None = None) -> str:
    """Text as a British English speaker would read it aloud."""
    t = str(text or "")
    for word, say in (lexicon or {}).items():                                                    # the owner's dictionary first: it wins
        flags = 0 if any(c.isupper() for c in word) else re.I
        t = re.sub(r"(?<!\w)" + re.escape(word) + r"(?!\w)", lambda _m, s=say: s, t, flags=flags)
    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", _date, t)                                       # 2026-12-18 -> 18 December 2026
    t = re.sub(r"(\d)\s?%", r"\1 per cent", t)
    t = re.sub(r"\bv(\d+(?:\.\d+)+)\b", lambda m: "version " + m.group(1).replace(".", " point "), t)
    t = re.sub(r"(?<![\d.])(\d+(?:\.\d+)?)\s?(" + "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True)) + r")\b",
               lambda m: f"{m.group(1)} {UNITS[m.group(2)]}", t)
    t = re.sub(r"(?<![\d\-/:.])(\d+)\s?[–-]\s?(\d+)(?![\d\-/:])", _range, t)                     # 3-5 -> 3 to 5 (not codes, dates, times)
    t = re.sub(r"\s&\s", " and ", t)
    for pat, rep in ABBREV:
        t = re.sub(pat, rep, t)
    t = re.sub(r"\b(" + "|".join(sorted(map(re.escape, ACRONYMS), key=len, reverse=True)) + r")\b", lambda m: ACRONYMS[m.group(1)], t)
    return re.sub(r"\s{2,}", " ", t).strip()
