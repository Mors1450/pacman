"""Speech -> command understanding, in two general steps (no per-phrase hacks).

1. REPAIR (`repair_phrase`): the recogniser often splits or garbles the NAMES of things ("you to" for YouTube, "spot a fie", "net flicks").
   Every window of 1-3 heard words is compared, by spelling AND by sound, with the words that matter to commands - service names, app names,
   your contacts - and replaced only when it fits the position in the sentence (after "open/play/on/..." or before "video/for/and")
   or the recogniser itself was unsure of those words. Confident, ordinary English is never touched.

2. PARSE (`parse_media`): a request that mentions a video/music service, or just "a video", is understood as an ACTION on a SERVICE with a
   TOPIC, a CREATOR and a "newest" flag, wherever those words sit in the sentence: "open YouTube and find a video about hacking",
   "search YouTube for AI agents and play it", "play a video about Linux", "the latest video from Fireship". The topic is what is left once
   the verbs, service name and filler are taken away; if nothing is left it says so (so PacMan can ask instead of guessing)."""
from __future__ import annotations

import difflib
import re

from ..computer.services import CATALOG, resolve
from .repair import COMMON, phonetic

PREV_CONTEXT = {"open", "launch", "start", "play", "watch", "search", "find", "visit", "load", "on", "in", "using", "via", "go", "show"}
NEXT_CONTEXT = {"video", "videos", "for", "and", "app", "website", "site", "music", "then", "to", "channel"}
# real English words that sound like a service name; never rewritten unless the recogniser was unsure of them
# words that are part of the command grammar itself: a window containing one of them is a real sentence part, never a mangled name
HARD = {"a", "an", "the", "is", "are", "was", "were", "what", "whats", "me", "my", "video", "videos", "play", "watch", "find", "search", "open", "show", "about", "for", "and", "then",
        "it", "that", "this", "of", "in", "on", "i", "we", "please", "some", "any", "can", "could", "would", "want", "wanna", "like", "let", "get", "put", "give", "pull", "bring", "look", "go", "from", "with"}
LOOKALIKES = {"credit", "reading", "redirect", "target", "market", "prime", "drive", "docs", "maps", "kali"}
VIDEO_SERVICES = ("youtube", "netflix", "twitch", "vimeo", "tiktok", "hulu", "disney plus", "prime video", "max")

VERB_PLAY = r"play|watch|stream|listen to|put on|show me|pull up"
VERB_FIND = r"find|search(?: for)?|look(?: up| for)?|get me|get|show|give me|pick|choose|queue"
VERB_OPEN = r"open|launch|start|go to|visit|load|bring up"
NEWEST = re.compile(r"\b(?:latest|newest|most recent|recent|new(?:est)?|last|just (?:uploaded|posted))\b")
FILLER = {"a", "an", "the", "some", "any", "one", "something", "anything", "random", "good", "nice", "cool", "great", "interesting", "video", "videos", "clip", "clips",
          "to", "and", "then", "it", "that", "me", "for", "on", "in", "up", "please", "now", "just", "can", "you", "could", "would", "i", "want", "wanna", "like", "play",
          "watch", "find", "search", "open", "go", "show", "get", "of", "about", "from", "with", "let", "lets", "let's", "my", "be", "so", "okay", "ok", "hey", "also", "too",
          "pull", "bring", "put", "start", "launch", "look", "listen", "stream", "give", "pick", "choose", "this", "these", "those", "new", "latest", "newest", "recent", "last"}


def _terms(extra: list[str] | None = None) -> list[str]:
    out: list[str] = []
    for s in CATALOG:
        for a in s.aliases + (s.name,):
            if len(a.replace(" ", "")) >= 5:
                out.append(a.replace(" ", ""))
    for w in extra or []:
        w = re.sub(r"[^a-z]", "", str(w).lower())
        if len(w) >= 5:
            out.append(w)
    return sorted(set(out))


def _sim(joined: str, term: str) -> float:
    a = difflib.SequenceMatcher(a=joined, b=term).ratio()
    b = difflib.SequenceMatcher(a=phonetic(joined), b=phonetic(term)).ratio()
    return a if (a >= .72 or b < .8 or a < .55) else max(a, .72)


def repair_phrase(text: str, confs: dict[str, float] | None = None, extra_terms: list[str] | None = None) -> tuple[str, list[str]]:
    """Rewrite garbled/split names to the real ones. Returns (text, ["you to->youtube", ...])."""
    toks = text.split()
    low = [re.sub(r"[^a-z0-9']", "", t.lower()) for t in toks]
    terms = _terms(extra_terms)
    notes: list[str] = []
    out: list[str] = []
    i = 0
    while i < len(toks):
        done = False
        for n in (3, 2, 1):
            if i + n > len(toks):
                continue
            win = low[i:i + n]
            joined = "".join(win)
            if len(joined) < 4 or not joined.isalpha() or joined in terms:
                continue
            if any(w in terms for w in win):
                break
            hard = any(w in HARD for w in win)
            if hard and (n == 1 or win[0] in HARD):
                continue
            doubtful = confs is not None and any(confs.get(w, 1.0) < .8 for w in win)
            prev = low[i - 1] if i else ""
            nxt = low[i + n] if i + n < len(low) else ""
            fits = prev in PREV_CONTEXT or nxt in NEXT_CONTEXT or i == 0
            best, score = "", 0.0
            for term in terms:
                if abs(len(term) - len(joined)) > 3:
                    continue
                s = _sim(joined, term)
                if s > score:
                    best, score = term, s
            if not best:
                continue
            need = .72 if n > 1 else .8
            if score < need or not (fits or doubtful):
                continue
            if hard and score < .85:
                continue                                     # "spot a fie" is clearly Spotify; "what is" is not WhatsApp
            if n > 1 and joined[:3] != best[:3]:
                continue                                     # a split-up name starts like the name ("you to" -> youtube)
            if n == 1 and (win[0] in COMMON or win[0] in LOOKALIKES or best in LOOKALIKES) and prev not in {"open", "launch", "start", "play", "watch", "visit", "load"}:
                continue                                     # "credit card" is not Reddit; only "open credit" might be
            if n == 1 and win[0] in {t for s in CATALOG for t in s.aliases}:
                continue
            real = next((s.name for s in CATALOG if best in {a.replace(" ", "") for a in s.aliases + (s.name,)}), best)
            fixed = real if " " not in real else real
            out.append(fixed)
            notes.append(f"{' '.join(toks[i:i + n])}->{fixed}")
            i += n
            done = True
            break
        if not done:
            out.append(toks[i])
            i += 1
    return " ".join(out), notes


def _find_service(low: str):
    best = None
    for s in CATALOG:
        for a in sorted(s.aliases + (s.name,), key=len, reverse=True):
            m = re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", low)
            if m and (best is None or len(a) > len(best[1])):
                best = (s, a, m)
    return best


def _clean_topic(t: str) -> str:
    t = re.sub(r"\b(?:and|then)\s+(?:play|watch|open|show|put on)\s+(?:it|that|one|this|them)\b.*$", "", t).strip()
    t = re.sub(r"\b(?:please|for me|right now|now)\b", " ", t)
    words = [w for w in re.findall(r"[a-z0-9+#'.-]+", t) if w]
    while words and words[0] in FILLER:
        words.pop(0)
    while words and words[-1] in FILLER:
        words.pop()
    return " ".join(words)[:100]


def parse_media(text: str) -> dict | None:
    """-> {service, action, topic, creator, newest} or None when this isn't a video/music-service request."""
    low = re.sub(r"\s+", " ", text.lower().strip().rstrip("?!. ")).replace("you tube", "youtube")
    svc = _find_service(low)
    has_video = bool(re.search(r"\b(?:videos?|clips?|tutorials?)\b", low))
    if svc is None and not has_video:
        return None
    if svc is not None and svc[0].name not in VIDEO_SERVICES and svc[0].kind != "video":
        return None                                     # music/shop/web services keep their own (existing) handling
    service = svc[0].name if svc else "youtube"
    rest = low if svc is None else (low[:svc[2].start()] + " " + low[svc[2].end():])
    rest = re.sub(r"\s+", " ", rest).strip()
    if svc is None and not re.match(r"^(?:(?:please|can you|could you|hey|i want to|i wanna|let'?s|lets)\s+)*(?:" + VERB_PLAY + "|" + VERB_FIND + ")\\b", rest):
        return None                                     # "that video was great" is not a request
    verbs = re.findall(r"\b(" + VERB_PLAY + "|" + VERB_FIND + "|" + VERB_OPEN + r")\b", rest)
    action = "open"
    if any(re.fullmatch(VERB_PLAY, v) for v in verbs):
        action = "play"
    elif any(re.fullmatch(VERB_FIND, v) for v in verbs):
        action = "search" if re.search(r"\bsearch\b|\blook (?:up|for)\b", rest) and not re.search(r"\b(?:play|watch)\b", rest) else "play"
    newest = bool(NEWEST.search(rest))
    creator = ""
    m = re.search(r"\b(?:from|by)\s+((?:this|that|the same|my favou?rite)\s+(?:creator|channel|guy|person|youtuber|uploader)|him|her|them)\b", rest)
    if m:
        creator = "this"
        rest = rest[:m.start()] + rest[m.end():]
    else:
        m = re.search(r"\b(?:from|by|on the channel|on)\s+(?!youtube\b)([a-z0-9][a-z0-9 .'&-]{1,40}?)(?:\s+(?:and|then)\b|$)", rest) if re.search(r"\b(?:latest|newest|recent|new|last)\b", rest) or re.search(r"\bby\b", rest) else None
        if m:
            creator = re.sub(r"\s+(?:on|in|at|via|using)$", "", m.group(1).strip())
            rest = rest[:m.start()] + rest[m.end():]
    topic = ""
    m = re.search(r"\b(?:about|regarding|covering|on the topic of|related to|featuring|called|named|titled)\s+(.+)$", rest) or re.search(r"\bon\s+(?!the\b)(.+)$", rest) if " about " in rest + " " or re.search(r"\b(?:regarding|covering|called|named|titled|featuring)\b", rest) else None
    if m:
        topic = _clean_topic(m.group(1))
    if not topic:
        m = re.search(r"\bfor\s+(.+)$", rest)
        topic = _clean_topic(m.group(1)) if m else _clean_topic(rest)
    if creator and creator != "this" and not topic:
        topic = ""
    return {"service": service, "action": action, "topic": topic, "creator": creator, "newest": newest}


def media_intent(text: str) -> dict | None:
    """A ready tool call for the offline brain, or None."""
    p = parse_media(text)
    if p is None or (p["action"] == "open" and not p["topic"] and not p["creator"]):
        return None                                         # plain "open YouTube" keeps its normal handling
    args = {"action": p["action"], "query": p["topic"], "service": p["service"]}
    if p["creator"]:
        args["creator"] = p["creator"]
    if p["newest"]:
        args["newest"] = "true"
    what = (p["topic"] or (f"the latest from {p['creator']}" if p["creator"] else "")).strip()
    return {"tool": "service.go", "args": args, "say": f"Looking for {what} on {p['service'].title()}." if what else f"Opening {p['service'].title()}."}


_QUESTION = re.compile(r"^(?:what|who|whom|whose|when|where|why|how|which|is|are|am|was|were|do|does|did|can|could|would|will|shall|should|has|have|had|may|might)\b", re.I)


def punctuate(text: str) -> str:
    """The recogniser gives lower-case words with no punctuation. Rebuild a readable sentence: capital letters, "I", and a ? or . at the end
    (questions are recognised by how they start). Used for what you see on screen and what the model reads - commands are matched case-blind."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return t
    t = re.sub(r"\bi\b", "I", t)
    t = re.sub(r"\bi'(m|ll|ve|d)\b", lambda m: "I'" + m.group(1), t, flags=re.I)
    t = t[0].upper() + t[1:]
    if t[-1] not in ".?!":
        t += "?" if _QUESTION.match(t) else "."
    return t
