"""Understanding how people really talk: "um, open, open chrome, no wait, firefox" -> "open firefox".

Pure text, no model. Four things are cleaned up, in this order:
  1. fillers ("um", "uh", "er", "hmm", "you know", "I mean" at the start of a thought)
  2. stutters and repeats ("open open firefox", "set a set a timer")
  3. self-corrections ("... no wait ...", "... sorry I meant ...", "scratch that ...", "actually ...") - the LAST version wins,
     and a bare number/name replaces the same kind of word in the earlier half ("timer for five no ten minutes")
  4. trailing-off detection (`is_unfinished`) so the microphone loop keeps listening instead of acting on half a sentence.
Anything it is not sure about is left alone: it only ever removes words, it never invents any."""
from __future__ import annotations

import re

FILLERS = r"(?:u+m+|u+h+|e+r+m*|a+h+m*|h+m+|m+m+|uh[- ]huh|you know|kind of like|sort of like)"
_FILL = re.compile(rf"(?:(?<=\s)|^)(?:{FILLERS})(?=[\s,.!?]|$)[,]?\s*", re.I)
_REPEAT = re.compile(r"\b((?:\w+\s+){0,2}\w+)(?:[\s,]+\1\b)+", re.I)
_WORD = re.compile(r"\b(\w+)(?:[\s,-]+\1\b)+", re.I)
# markers that say "forget what I just said"
_CORR = re.compile(r"\b(?:no+\s*,?\s*wait|wait\s*,?\s*no|no no+|no\s+sorry|sorry\s*,?\s*i\s+(?:meant|mean)|i\s+mean(?:t)?|scratch that|never\s*mind\s+that|"
                   r"let me (?:start|say that) (?:again|over)|or rather|rather|actually\s*,?\s*(?:no|make it|i want|let's)|make that|no\s+i\s+(?:meant|mean|said))\b[,.]?\s*", re.I)
NUM = re.compile(r"^(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|hundred)$", re.I)
_DANGLING = {"and", "or", "but", "then", "the", "a", "an", "to", "for", "of", "on", "in", "at", "with", "my", "your", "that", "this", "is",
             "um", "uh", "er", "hmm", "so", "like", "because", "if", "when", "from", "into", "about", "by", "i", "can", "could", "also", "plus"}


def strip_fillers(text: str) -> str:
    out = _FILL.sub("", " " + text + " ").strip()
    return re.sub(r"\s{2,}", " ", out).strip(" ,")


def collapse_repeats(text: str) -> str:
    """'open open firefox' -> 'open firefox'; 'set a set a timer' -> 'set a timer'. Real doubles ('that that', 'had had') are kept when they're grammatical."""
    keep = {"that", "had", "bye", "no", "very", "so"}

    def one(m):
        return m.group(0) if m.group(1).lower() in keep and m.group(0).lower().count(m.group(1).lower()) == 2 and " " not in m.group(1) else m.group(1)

    t = _REPEAT.sub(one, text)
    return _WORD.sub(one, t)


def apply_corrections(text: str) -> str:
    """The last version wins. 'open chrome no wait open firefox' -> 'open firefox'. 'timer for five no wait ten minutes' -> 'timer for ten minutes'."""
    parts = _CORR.split(text)
    if len(parts) < 2:
        return text
    head, tail = parts[-2].strip(" ,."), parts[-1].strip(" ,.")
    if not tail:                                    # "open firefox, no wait" - nothing replaced it: keep the earlier thought
        return " ".join(p for p in parts[:-1] if p.strip()).strip()
    first = tail.split()[0] if tail.split() else ""
    hw = head.split()
    if NUM.match(first) and len(tail.split()) <= 3:                 # a bare number replaces the last number before it
        for i in range(len(hw) - 1, -1, -1):
            if NUM.match(hw[i]):
                return " ".join(hw[:i] + tail.split() if len(tail.split()) > 1 else hw[:i] + [first]) + ""
    # tail is a whole new request (starts with a verb the head also starts with), or a short noun that replaces the head's last object
    verbs = {w.lower() for w in hw[:1]}
    if tail.split()[0].lower() in verbs or len(tail.split()) >= max(3, len(hw) - 1):
        return tail
    if len(tail.split()) <= 3 and len(hw) >= 2:                      # "open chrome no wait firefox": swap the object
        return " ".join(hw[: max(1, len(hw) - len(tail.split()))] + tail.split())
    return tail


def clean(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return t
    t = strip_fillers(t)
    t = collapse_repeats(t)
    t = apply_corrections(t)
    t = re.sub(r"\s{2,}", " ", t).strip(" ,")
    return t or (text or "").strip()


def is_unfinished(text: str) -> bool:
    """True when the sentence clearly trails off ('open the', 'remind me to uh', 'and'). The microphone loop then waits a little longer."""
    w = re.findall(r"[a-z']+", (text or "").lower())
    return bool(w) and (w[-1] in _DANGLING or text.rstrip().endswith(("...", ",", "-")))
