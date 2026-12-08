"""How Pakman sounds: personality sliders (formality, humor, verbosity) you can change by voice, plus automatic tuning
for the time of day and for how you sound right now.

Three layers, each one nudges the one before and none of them touches what Pakman is ALLOWED to do:
  1. your sliders (config `style.*`, 0-10)                      - "be more formal", "fewer jokes", "keep it short"
  2. time of day (`style.auto_time`)                           - quieter and slower at night, snappier in the morning
  3. your mood hint (`style.auto_mood`, from core/mood.py)     - shorter and calmer when you sound tense, gentler when you sound low

`compute()` returns a Style: a note for the model's prompt, how long spoken answers may be, and speech speed/volume factors."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

TRAITS = ("formality", "humor", "verbosity")
DEFAULTS = {"formality": 4, "humor": 3, "verbosity": 5}
WORDS = {                              # spoken words -> traits and directions
    "formal": "formality", "formality": "formality", "polite": "formality", "professional": "formality",
    "casual": "formality", "relaxed": "formality", "informal": "formality",
    "funny": "humor", "funnier": "humor", "jokes": "humor", "joke": "humor", "humor": "humor", "humour": "humor", "witty": "humor", "serious": "humor",
    "short": "verbosity", "shorter": "verbosity", "brief": "verbosity", "briefer": "verbosity", "concise": "verbosity",
    "detailed": "verbosity", "detail": "verbosity", "longer": "verbosity", "thorough": "verbosity", "verbose": "verbosity", "chatty": "verbosity",
}
NEGATIVE_WORDS = {"casual", "relaxed", "informal", "serious", "short", "shorter", "brief", "briefer", "concise"}   # these push their trait DOWN when asked for


def clamp(v, lo=0, hi=10) -> int:
    return max(lo, min(hi, int(round(float(v)))))


def get_traits(cfg) -> dict[str, int]:
    out = {}
    for k, d in DEFAULTS.items():
        try:
            out[k] = clamp(cfg.get(f"style.{k}", d))
        except (TypeError, ValueError):
            out[k] = d
    return out


def parse_hhmm(s: str, default: float) -> float:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(s or ""))
    return int(m.group(1)) + int(m.group(2)) / 60 if m and int(m.group(1)) < 24 and int(m.group(2)) < 60 else default


def daypart(cfg, now: float | None = None) -> str:
    """'night' | 'morning' | 'day' from the local clock."""
    lt = time.localtime(now if now is not None else time.time())
    h = lt.tm_hour + lt.tm_min / 60
    start, end = parse_hhmm(cfg.get("style.night_start", "22:00"), 22.0), parse_hhmm(cfg.get("style.night_end", "06:00"), 6.0)
    morning_end = parse_hhmm(cfg.get("style.morning_end", "09:00"), 9.0)
    night = (h >= start or h < end) if start > end else (start <= h < end)
    if night:
        return "night"
    return "morning" if end <= h < morning_end else "day"


@dataclass
class Style:
    formality: int = 4
    humor: int = 3
    verbosity: int = 5
    daypart: str = "day"
    mood: str = "neutral"
    speed: float = 1.0                 # speech speed multiplier
    volume: float = 1.0                # speech volume multiplier (espeak / paplay only; see voice._tts_cmds)
    max_chars: int = 400               # how much of a reply is read aloud
    reasons: list[str] = field(default_factory=list)

    def note(self) -> str:
        """A few plain lines for the model's system prompt."""
        lines = []
        if self.verbosity <= 1:
            lines.append("Answer in ONE short sentence. No preamble.")
        elif self.verbosity <= 3:
            lines.append("Keep replies to one or two short sentences.")
        elif self.verbosity >= 8:
            lines.append("Give fuller answers with reasons and options, but keep them speakable (no markdown).")
        elif self.verbosity >= 6:
            lines.append("Replies can run three or four sentences when it helps.")
        if self.formality <= 2:
            lines.append("Tone: relaxed and casual. Use natural contractions; keep it respectful and clear.")
        elif self.formality >= 6:
            lines.append("Tone: formal and precise. Avoid slang.")
        else:
            lines.append("Tone: natural, confident and plainspoken. Use contractions. Be professional without sounding stiff or overly polite.")
        if self.humor <= 0:
            lines.append("No jokes or wit at all.")
        elif self.humor >= 7:
            lines.append("A little playful humor is welcome - one light remark at most, never at the cost of getting it done.")
        if self.mood == "tense":
            lines.append("The user sounds tense or frustrated: be calm, direct and brief. No jokes, no filler, fix the problem first. If you got something wrong, say so plainly.")
        elif self.mood == "low":
            lines.append("The user sounds tired or low: be warm and gentle, keep it simple, don't pile on options.")
        elif self.mood == "upbeat":
            lines.append("The user sounds upbeat: match the energy lightly.")
        if self.daypart == "night":
            lines.append("It is late at night: be quiet and brief.")
        elif self.daypart == "morning":
            lines.append("It is morning: be snappy.")
        return ("STYLE:\n" + "\n".join("- " + x for x in lines) + "\n") if lines else ""


def compute(cfg, now: float | None = None, mood: str = "neutral", mood_conf: float = 1.0) -> Style:
    t = get_traits(cfg)
    s = Style(**t)
    why = s.reasons
    base_chars = int(cfg.get("voice.max_spoken_chars", 400))
    if cfg.get("style.auto_time", True):
        dp = daypart(cfg, now)
        s.daypart = dp
        if dp == "night":
            s.speed, s.volume = 0.92, float(cfg.get("style.night_volume", 0.6))
            s.verbosity = clamp(s.verbosity - 1)
            why.append("night: slower, quieter, briefer")
        elif dp == "morning":
            s.speed = 1.08
            why.append("morning: a bit snappier")
    if cfg.get("style.auto_mood", True) and mood in ("tense", "low", "upbeat") and mood_conf >= float(cfg.get("mood.min_confidence", 0.5)):
        s.mood = mood
        if mood == "tense":
            s.verbosity, s.humor = clamp(s.verbosity - 2), 0
            s.speed = min(s.speed, 1.0)
            why.append("you sound tense: calmer, shorter, no jokes")
        elif mood == "low":
            s.humor = clamp(s.humor - 1)
            s.speed = min(s.speed, 0.96)
            s.volume = min(s.volume, 0.85)
            why.append("you sound tired: gentler")
        else:
            why.append("you sound upbeat")
    # how much gets read aloud follows verbosity: 0 -> ~40%, 4 -> as configured, 10 -> ~230%
    factor = 0.4 + 0.15 * s.verbosity
    s.max_chars = max(120, min(1200, int(base_chars * (factor / 1.0) if s.verbosity != 4 else base_chars)))
    return s


# ---------------------------------------------------------------- changing the sliders (by voice or tool)
def adjust(cfg, trait: str, direction: str = "", value: str = "") -> str:
    trait = (trait or "").strip().lower()
    trait = WORDS.get(trait, trait)
    if trait not in TRAITS:
        raise ValueError("trait must be one of: " + ", ".join(TRAITS))
    cur = get_traits(cfg)[trait]
    if str(value).strip() != "":
        try:
            new = clamp(float(value))
        except ValueError as e:
            raise ValueError("the value must be a number from 0 to 10") from e
    else:
        d = (direction or "").lower()
        if d in ("up", "more", "increase", "higher"):
            new = clamp(cur + 2)
        elif d in ("down", "less", "decrease", "lower"):
            new = clamp(cur - 2)
        elif d in ("max", "maximum", "full"):
            new = 10
        elif d in ("min", "minimum", "none", "off"):
            new = 0
        elif d in ("reset", "default"):
            new = DEFAULTS[trait]
        else:
            raise ValueError("say more, less, or a number from 0 to 10")
    cfg.set(f"style.{trait}", new)
    return f"{trait.capitalize()} is now {new} out of 10." + (" (Unchanged: already at the limit.)" if new == cur else "")


def reset(cfg) -> str:
    for k, d in DEFAULTS.items():
        cfg.set(f"style.{k}", d)
    return "Personality reset to the defaults."


def describe(cfg, now: float | None = None, mood: str = "neutral", mood_conf: float = 1.0) -> str:
    t = get_traits(cfg)
    s = compute(cfg, now, mood, mood_conf)
    out = [f"Formality {t['formality']}/10, humor {t['humor']}/10, verbosity {t['verbosity']}/10."]
    if s.reasons:
        out.append("Right now: " + "; ".join(s.reasons) + ".")
    out.append(f"I read up to {s.max_chars} characters aloud, at {s.speed:.2f}x speed" + (f", volume {s.volume:.0%}" if s.volume != 1.0 else "") + ".")
    out.append("Change it by saying 'be more formal', 'fewer jokes', 'keep it short', or 'reset personality'.")
    return " ".join(out)


# ---------------------------------------------------------------- understanding "be more formal"
def parse_request(text: str) -> tuple[str, str] | None:
    """('formality', 'up') from 'be more formal' / 'less jokes' / 'keep answers short' / 'explain more'. None if it isn't about style."""
    t = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", (text or "").lower())).strip()
    t = re.sub(r"^(?:please |can you |could you |hey pacman |pacman )+", "", t)
    if re.fullmatch(r"(?:reset|restore) (?:your |the )?(?:personality|style|tone)(?: settings)?(?: to default)?", t):
        return ("reset", "")
    if re.fullmatch(r"(?:talk|speak|act|be) (?:normal|normally|like yourself)", t):
        return ("reset", "")
    m = re.fullmatch(r"(?:be|get|sound|talk|speak|act|become) (?:a (?:little|bit) |much |way |so |very |a lot |far )?(more|less) (formal|casual|funny|serious|brief|concise|detailed|thorough|chatty|polite|professional|relaxed|witty|verbose)(?: please)?", t)
    if m:
        trait = WORDS[m.group(2)]
        up = m.group(1) == "more"
        if m.group(2) in NEGATIVE_WORDS:                       # "more casual" = less formal; "more serious" = less humor; "more brief" = less verbose
            up = not up
        return (trait, "up" if up else "down")
    m = re.fullmatch(r"(?:be |sound |get |talk |speak )?(formal|professional|casual|relaxed|funnier|funny|serious|shorter|briefer|brief|concise|longer|detailed|chattier)(?: please| from now on| now)?", t)
    if m:
        w = m.group(1)
        trait = WORDS.get(w) or {"chattier": "verbosity"}.get(w)
        down = w in NEGATIVE_WORDS
        return (trait, "down" if down else "up")
    if re.fullmatch(r"(?:fewer|less|no|stop (?:with )?(?:the )?|stop making |don'?t (?:make|tell) (?:any )?)\s*(?:jokes?|joking|humou?r)(?: please)?", t) or re.fullmatch(r"(?:stop|quit) joking(?: around)?", t):
        return ("humor", "min" if re.match(r"no |stop|quit|don", t) else "down")
    if re.fullmatch(r"(?:more|a few more|tell more) (?:jokes?|humou?r)", t) or re.fullmatch(r"(?:make|tell) (?:me )?(?:more )?jokes", t):
        return ("humor", "up")
    if re.fullmatch(r"(?:keep (?:your |the )?(?:answers?|replies|responses|it|things)|make (?:your |the )?(?:answers?|replies|responses))\s+(?:very |really )?(?:short|brief|shorter|concise|snappy)", t) or re.fullmatch(r"(?:shorter|briefer|short|brief) (?:answers?|replies|responses)(?: please)?", t):
        return ("verbosity", "down")
    if re.fullmatch(r"(?:give|tell|explain|go) (?:me )?(?:more|longer|fuller) (?:detail|details|answers?|replies|explanations?)", t) or re.fullmatch(r"(?:explain|elaborate|go into detail|say) more(?: from now on)?", t) or re.fullmatch(r"(?:longer|more detailed|fuller) (?:answers?|replies|responses)(?: please)?", t):
        return ("verbosity", "up")
    m = re.fullmatch(r"set (?:your )?(formality|humou?r|verbosity) (?:to|at) (\d+|zero|ten|max|min)", t)
    if m:
        trait = WORDS[m.group(1)] if m.group(1) in WORDS else "humor"
        val = {"zero": "0", "ten": "10", "max": "10", "min": "0"}.get(m.group(2), m.group(2))
        return (trait, "=" + val)
    return None


def apply_request(cfg, trait: str, direction: str) -> str:
    """Carry out what parse_request() understood."""
    if trait == "reset":
        return reset(cfg)
    if direction.startswith("="):
        return adjust(cfg, trait, "", direction[1:])
    return adjust(cfg, trait, direction)
