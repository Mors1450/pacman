"""Media recommendations from what you've TOLD Pakman you like (blueprint 488).

Sources: only your explicit preference memories ('I love Radiohead', 'I don't like horror films'), which Pakman already
keeps under Memory > preferences where you can read, edit or delete them. No watch, listen or browsing history is read.
The model suggests titles and must say which of your statements each one follows from; a suggestion that cites no real
statement of yours is dropped, and so is one that names something you said you dislike. Titles and facts come from the
model, so they are labelled as suggestions to check.
"""
from __future__ import annotations

import json
import re

KINDS = {"movie": "movies", "film": "movies", "movies": "movies", "show": "TV shows", "series": "TV shows", "tv": "TV shows",
         "music": "music (artists or albums)", "song": "songs", "songs": "songs", "album": "albums", "artist": "artists",
         "book": "books", "books": "books", "read": "books", "game": "video games", "games": "video games",
         "podcast": "podcasts", "podcasts": "podcasts", "anime": "anime", "watch": "films or TV shows"}
MEDIA = re.compile(r"\b(music|song|songs|album|band|artist|singer|rapper|playlist|genre|rock|pop|jazz|hip.?hop|rap|metal|"
                   r"classical|indie|country|edm|techno|movie|movies|film|films|cinema|show|shows|series|tv|netflix|anime|"
                   r"documentar(?:y|ies)|comed(?:y|ies)|horror|thriller|sci-?fi|fantasy|romance|drama|book|books|novel|"
                   r"novels|author|reading|game|games|gaming|rpg|shooter|podcast|podcasts|spotify|youtube)\b", re.I)
GENERIC = {"films", "film", "movies", "movie", "music", "songs", "song", "shows", "show", "books", "book", "games", "game",
           "series", "albums", "album", "podcasts", "podcast", "much", "really", "very", "that", "this", "with", "kind", "stuff"}
NEGATIVE = re.compile(r"\b(?:dislikes?|hates?|can't stand|doesn't like|does not like|don't like|not a fan of|never)\b", re.I)
SYSTEM = ("You recommend media. Use ONLY the user's numbered statements. Reply with ONLY JSON: {\"picks\": [{\"title\": str, "
          "\"by\": str, \"year\": str, \"because\": [int], \"why\": str}]}. 'because' lists the numbers of the statements the pick "
          "follows from. Never pick something the user said they dislike. If you are not sure a title exists, leave it out.")


def stated(memory, limit: int = 40) -> list[str]:
    try:
        rows = memory._live("preference", 1500)
    except Exception:  # noqa: BLE001
        rows = []
    out = []
    for r in rows:
        t = str(r.get("text") or "").strip()
        if t and MEDIA.search(t):
            out.append(t[:200])
    return out[-limit:]


def _dislikes(prefs: list[str]) -> list[str]:
    words = []
    for p in prefs:
        if NEGATIVE.search(p):
            tail = NEGATIVE.split(p, maxsplit=1)[-1]
            words += [w.lower() for w in re.findall(r"[A-Za-z][\w'-]{3,}", tail) if w.lower() not in GENERIC]
    return words


def recommend(router, memory, kind: str = "", mood: str = "", n: int = 5) -> str:
    k = (kind or "").strip().lower()
    what = KINDS.get(k) or KINDS.get(k.rstrip("s")) or "anything (music, films, shows, books, games)"
    prefs = stated(memory)
    if not prefs:
        return ("I only recommend from what you've told me you like, and I don't have any of that yet. Tell me, e.g. 'I love "
                "Radiohead' or 'I don't like horror films', and I'll remember it (you can see and delete it under Memory).")
    numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(prefs, 1))
    ask = f"Recommend {n} {what}" + (f" for this mood: {mood}" if mood else "") + f".\nThe user's statements:\n{numbered}"
    try:
        comp = router.complete([{"role": "user", "content": ask}], SYSTEM, hint="normal", json_mode=True, max_tokens=900,
                               temperature=0.6)
    except Exception as e:  # noqa: BLE001
        return f"Couldn't get recommendations: {e}"
    if getattr(comp, "backend", "") == "offline":
        return "No AI model is available to suggest titles right now."
    m = re.search(r"\{.*\}", comp.text or "", re.S)
    try:
        picks = json.loads(m.group(0)).get("picks") if m else None
    except ValueError:
        picks = None
    if not isinstance(picks, list):
        return "The model didn't give usable suggestions; try again."
    bad = _dislikes(prefs)
    kept, dropped = [], 0
    for p in picks:
        if not isinstance(p, dict) or not str(p.get("title") or "").strip():
            dropped += 1
            continue
        refs = [int(x) for x in (p.get("because") or []) if str(x).isdigit() and 1 <= int(x) <= len(prefs)]
        blob = (str(p.get("title")) + " " + str(p.get("why") or "")).lower()
        if not refs or any(re.search(rf"\b{re.escape(w)}\b", blob) for w in bad):
            dropped += 1
            continue
        kept.append((p, refs))
    if not kept:
        return "None of the suggestions followed from what you've told me, so I'm not showing them. Tell me a bit more about what you like."
    lines = [f"Based only on what you've told me ({len(prefs)} preference{'s' if len(prefs) != 1 else ''}):"]
    for p, refs in kept[:n]:
        by = " - ".join(x for x in (str(p.get("by") or "").strip(), str(p.get("year") or "").strip()) if x)
        lines.append(f"  - {str(p['title']).strip()}" + (f" ({by})" if by else "") + f": {str(p.get('why') or '').strip()[:160]}")
        lines.append(f"    because you said: \"{prefs[refs[0] - 1]}\"")
    if dropped:
        lines.append(f"({dropped} suggestion{'s' if dropped != 1 else ''} left out: no link to what you said, or close to something you dislike.)")
    lines.append("These are AI suggestions: check a title exists before you go looking for it. No watch or listening history was used.")
    return "\n".join(lines)
