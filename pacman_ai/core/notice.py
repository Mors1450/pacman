"""Remembering you without being told: personal facts YOU say in passing ("I live in Toronto", "call me Caleb",
"my favourite artist is Drake") are kept as memories tagged "noticed" (visible, editable and forgettable on the Memory page).

Only your own words count - never web pages, files or tool output - and nothing that looks like a secret or an account
number is kept. A few facts also switch the matching setting on: your city feeds the weather, your team feeds the scores,
"call me X" is how Pakman addresses you (only if you haven't chosen a name already)."""
from __future__ import annotations

import re

SECRETISH = re.compile(r"\b(?:password|passcode|pin|ssn|social insurance|credit card|card number|bank|account number|api key|token|secret)\b|\d{5,}", re.I)
_NAME = r"([A-Z][a-zA-Z'-]{1,20}(?: [A-Z][a-zA-Z'-]{1,20})?)"
_THING = r"(.{2,40}?)"

PATTERNS = [
    (re.compile(r"\bi (?:live|stay) in " + _THING + r"(?:[.,!]|$| and | but )", re.I), "lives in {}", "city"),
    (re.compile(r"\bi'?m (?:from|based in) " + _THING + r"(?:[.,!]|$| and | but )", re.I), "is from {}", None),
    (re.compile(r"\b(?:my name is|call me) " + _NAME + r"\b"), "name: {}", "name"),
    (re.compile(r"\bmy birthday is (?:on )?" + _THING + r"(?:[.,!]|$)", re.I), "birthday: {}", None),
    (re.compile(r"\bi (?:work (?:at|for)|am working at) " + _THING + r"(?:[.,!]|$| and | but )", re.I), "works at {}", None),
    (re.compile(r"\bi(?:'m| am) a (student|nurse|teacher|developer|programmer|mechanic|electrician|gamer|streamer|chef|designer|"
                r"engineer|plumber|carpenter|cashier|manager|driver|artist|musician|writer)\b", re.I), "is a {}", None),
    (re.compile(r"\bmy (?:favou?rite|fav) (song|artist|band|singer|rapper|team|food|colou?r|game|movie|show|drink|car|sport) is " + _THING
                + r"(?:[.,!]|$| and | but )", re.I), "favourite {}: {}", "fav"),
    (re.compile(r"\bi'?m a (?:huge |big )?" + _THING + r" fan\b", re.I), "fan of {}", "fan"),
    (re.compile(r"\bi (?:really )?(?:love|like) (?:listening to |playing |watching )?" + _THING + r"(?:[.,!]|$| a lot)", re.I), "likes {}", None),
    (re.compile(r"\bi (?:hate|don'?t like|can'?t stand) " + _THING + r"(?:[.,!]|$)", re.I), "dislikes {}", None),
]
SKIP_LIKES = re.compile(r"^(?:it|this|that|you|that one|them|him|her|to|the way|when|how|what|your)\b", re.I)


def notice(text: str) -> list[tuple[str, str | None, str]]:
    """[(memory text, setting kind or None, raw value)] found in one thing the user said."""
    t = (text or "").strip()
    if not t or len(t) > 300 or SECRETISH.search(t) or t.endswith("?"):
        return []
    out = []
    for rx, fmt, kind in PATTERNS:
        m = rx.search(t)
        if not m:
            continue
        groups = [g.strip(" .,!") for g in m.groups()]
        val = groups[-1]
        if not val or len(val.split()) > 5 or (fmt.startswith(("likes", "dislikes")) and SKIP_LIKES.match(val)):
            continue
        out.append(("The user " + fmt.format(*groups) if not fmt.startswith(("name", "birthday", "favourite")) else
                    ("The user's " + fmt.format(*groups)), kind if kind != "fav" else ("team" if groups[0].lower() == "team" else None), val))
    return out


def apply(text: str, memory, cfg, audit=None) -> list[str]:
    """Store what was noticed (deduplicated by the memory store) and switch on the matching settings. Returns what was kept."""
    kept = []
    for fact, kind, val in notice(text):
        try:
            memory.add(fact, kind="fact", tags="noticed", importance=2, source="noticed in what you said")
        except Exception:  # noqa: BLE001 - noticing is a bonus, never a failure
            continue
        kept.append(fact)
        try:
            if kind == "city" and not cfg.get("briefing.weather_location", ""):
                cfg.set("briefing.weather_location", val)
            elif kind in ("team", "fan") and not cfg.get("sports.team", "") and len(val.split()) <= 3:
                cfg.set("sports.team", re.sub(r"(?i)^the\s+", "", val))
            elif kind == "name" and cfg.get("persona.address", "sir") in ("", "sir"):
                cfg.set("persona.address", val)
        except Exception:  # noqa: BLE001
            pass
    if kept and audit is not None:
        try:
            audit.log("noticed", facts=len(kept))
        except Exception:  # noqa: BLE001
            pass
    return kept
