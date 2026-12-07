"""Smarter ears: repairs what the microphone heard BEFORE Pakman acts on it, and asks when it genuinely isn't sure.

The small speech model mishears ("log into my account" for something else, "h w c d as be dark"). Acting on garbage is worse than asking.

  1. learned fixes   - "no, I said open firefox" teaches it: next time that mishearing is corrected instantly (stored locally, deletable).
  2. vocabulary      - low-confidence words are snapped to YOUR words (contact names, app names, wake words, things you've said that worked)
                       when they sound alike. Confident words are never touched.
  3. second opinion  - if a more accurate engine (Whisper) is installed, a doubtful sentence is re-transcribed with it.
  4. ask, don't guess - a doubtful sentence that isn't a crisp known command becomes "Did you say ...?"; "yes" runs it, "no" drops it.
Every step is counted so the self-improvement loop can see how often hearing fails and what would help."""
from __future__ import annotations

import difflib
import re
import time
from dataclasses import dataclass, field

YES = re.compile(r"^(?:yes|yeah|yep|yup|correct|right|exactly|that'?s? (?:right|it|correct)|do it|go ahead|sure|affirmative)\b", re.I)
NO = re.compile(r"^(?:no|nope|nah|wrong|cancel|never ?mind|forget it|negative|not that)\b", re.I)
CORRECTION = re.compile(r"^(?:no[, ]+|nope[, ]+)?(?:i (?:said|meant|mean)|what i said was|i was saying|it was|say)\s+(.{3,})$", re.I)
COMMON = set("a an the and or of to in on at for with my me you it is are was be this that these those do does did can could will would "
             "please what who when where how why not no yes ok okay hey hi hello thanks thank pacman pac man".split())


def phonetic(word: str) -> str:
    """A tiny sound-alike key: 'phone'/'fone', 'kat'/'cat', 'night'/'nite' collapse to the same string."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    for a, b in (("ph", "f"), ("gh", ""), ("ck", "k"), ("kn", "n"), ("wr", "r"), ("wh", "w"), ("qu", "kw"), ("x", "ks"), ("c", "k"), ("q", "k"), ("z", "s")):
        w = w.replace(a, b)
    first, rest = w[0], re.sub(r"[aeiouyhw]", "", w[1:])
    return first + re.sub(r"(.)\1+", r"\1", rest)


def utterance_conf(words: list[dict] | None) -> float | None:
    cs = [float(w.get("conf", 1.0)) for w in (words or []) if isinstance(w, dict) and w.get("word") not in ("[unk]",)]
    return sum(cs) / len(cs) if cs else None


@dataclass
class Outcome:
    text: str
    unsure: bool = False
    question: str = ""
    notes: list[str] = field(default_factory=list)


class VoiceFixer:
    def __init__(self, db, cfg, vocab_fn=None, second_opinion=None, crisp_fn=None, now=time.time):
        self.db, self.cfg, self.vocab_fn, self.second_opinion, self.crisp_fn, self.now = db, cfg, vocab_fn, second_opinion, crisp_fn, now
        self.pending: tuple[str, float] | None = None      # (what it heard, when) while it waits for yes/no
        self.last: tuple[str, float] | None = None          # the last thing it acted on, so "I said ..." knows what to fix
        self._vocab: tuple[float, dict[str, str]] = (0.0, {})
        db.script("""CREATE TABLE IF NOT EXISTS voice_fixes(heard TEXT PRIMARY KEY, said TEXT, n INTEGER, ts REAL);
                     CREATE TABLE IF NOT EXISTS voice_stats(day TEXT, key TEXT, n INTEGER, PRIMARY KEY(day, key));""")

    # ---------------------------------------------------------------- bookkeeping
    def count(self, key: str) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(self.now()))
        self.db.run("INSERT INTO voice_stats(day,key,n) VALUES(?,?,1) ON CONFLICT(day,key) DO UPDATE SET n=n+1", (day, key))

    def stats(self, days: int = 7) -> dict[str, int]:
        since = time.strftime("%Y-%m-%d", time.localtime(max(0.0, self.now() - days * 86400)))
        return {r["key"]: r["n"] for r in self.db.query("SELECT key, SUM(n) n FROM voice_stats WHERE day>=? GROUP BY key", (since,))}

    def trouble_rate(self, days: int = 7) -> float:
        s = self.stats(days)
        heard = s.get("heard", 0)
        return (s.get("unsure", 0) + s.get("corrected", 0)) / heard if heard else 0.0

    # ---------------------------------------------------------------- learned fixes
    @staticmethod
    def _norm(t: str) -> str:
        return re.sub(r"[^a-z0-9' ]+", "", t.lower()).strip()

    def learn(self, heard: str, said: str) -> int:
        """Remember 'heard X, meant Y' - the whole sentence, plus the words that differ."""
        h, s = self._norm(heard), self._norm(said)
        if not h or not s or h == s:
            return 0
        n = self._store(h, s)
        hw, sw = h.split(), s.split()
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=hw, b=sw).get_opcodes():
            if tag == "replace" and i2 - i1 <= 3 and j2 - j1 <= 3:
                a, b = " ".join(hw[i1:i2]), " ".join(sw[j1:j2])
                if a not in COMMON:
                    self._store(a, b)
                    n += 1
        self.count("corrected")
        return n

    def _store(self, heard: str, said: str) -> int:
        self.db.run("INSERT INTO voice_fixes(heard,said,n,ts) VALUES(?,?,1,?) ON CONFLICT(heard) DO UPDATE SET said=excluded.said, n=n+1, ts=excluded.ts",
                    (heard, said, self.now()))
        return 1

    def fixes(self) -> list[dict]:
        return self.db.query("SELECT heard, said, n FROM voice_fixes ORDER BY n DESC, ts DESC LIMIT 200")

    def forget(self, heard: str) -> bool:
        h = self._norm(heard)
        self.db.run("DELETE FROM voice_fixes WHERE heard=? OR (?<>'' AND instr(?, heard)>0)", (h, h, h))   # also the word-level fixes it taught
        return True

    def apply_known(self, text: str) -> tuple[str, bool]:
        t = self._norm(text)
        row = self.db.one("SELECT said FROM voice_fixes WHERE heard=?", (t,))
        if row:
            return row["said"], True
        table = {r["heard"]: r["said"] for r in self.fixes() if " " in r["heard"] or True}
        out, changed = t, False
        for heard in sorted(table, key=len, reverse=True):
            if heard in COMMON:
                continue
            new = re.sub(r"(?<![a-z0-9'])" + re.escape(heard) + r"(?![a-z0-9'])", table[heard], out)
            if new != out:
                out, changed = new, True
        return (out, True) if changed else (text, False)

    # ---------------------------------------------------------------- vocabulary
    def vocabulary(self) -> dict[str, str]:
        """{phonetic key: word} of the words that matter to YOU."""
        t, cached = self._vocab
        if cached and self.now() - t < 300:
            return cached
        words: set[str] = set()
        try:
            words |= set(self.vocab_fn() if self.vocab_fn else [])
        except Exception:  # noqa: BLE001
            pass
        for w in list(self.cfg.get("voice.wake_words", []) or []) + [self.cfg.get("user_name") or "", self.cfg.get("persona.address") or ""]:
            words |= set(re.findall(r"[a-z']+", str(w).lower()))
        for r in self.fixes():
            words |= set(re.findall(r"[a-z']+", r["said"]))
        table = {}
        for w in words:
            if len(w) >= 4 and w not in COMMON:
                table.setdefault(phonetic(w), w)
        self._vocab = (self.now(), table)
        return table

    def snap(self, word: str) -> str | None:
        vocab = self.vocabulary()
        if word in vocab.values() or word in COMMON or len(word) < 3:
            return None
        key = phonetic(word)
        cand = vocab.get(key)
        if cand and difflib.SequenceMatcher(a=word, b=cand).ratio() >= 0.6:
            return cand
        best = difflib.get_close_matches(word, list(vocab.values()), n=1, cutoff=0.82)
        return best[0] if best else None

    def repair_words(self, text: str, words: list[dict] | None) -> tuple[str, list[str]]:
        notes = []
        conf = {}
        for w in words or []:
            if isinstance(w, dict):
                conf[str(w.get("word"))] = min(float(w.get("conf", 1.0)), conf.get(str(w.get("word")), 1.0))
        out = []
        for tok in text.split():
            c = conf.get(tok.lower())
            doubtful = (c is not None and c < 0.8) or (c is None and not words)
            fix = self.snap(tok.lower()) if doubtful else None
            if fix and fix != tok.lower():
                notes.append(f"{tok}->{fix}")
                out.append(fix)
            else:
                out.append(tok)
        return " ".join(out), notes

    # ---------------------------------------------------------------- the pipeline
    def process(self, text: str, words: list[dict] | None = None, audio: bytes = b"") -> Outcome:
        self.count("heard")
        notes: list[str] = []
        text, learned = self.apply_known(text)
        if learned:
            notes.append("learned fix")
            self.count("fixed")
        conf = utterance_conf(words)
        floor = float(self.cfg.get("voice.min_command_conf", 0.6))
        if conf is not None and conf < floor and audio and self.cfg.get("voice.second_opinion", True) and self.second_opinion:
            try:
                better = (self.second_opinion(audio) or "").strip()
            except Exception:  # noqa: BLE001
                better = ""
            if better:
                notes.append(f"second opinion: {better}")
                self.count("second_opinion")
                text, conf = better, 0.9
        text, snapped = self.repair_words(text, words)
        try:                                                  # split/garbled NAMES ("you to" -> youtube), judged by spelling, sound and position
            from .understand import repair_phrase
            cmap = {str(w.get("word")): float(w.get("conf", 1.0)) for w in (words or []) if isinstance(w, dict)} or None
            text, pnotes = repair_phrase(text, cmap, list(self.vocabulary().values()))
            snapped = snapped + pnotes
        except Exception:  # noqa: BLE001 - never let repair break hearing
            pass
        if snapped:
            notes.append("vocabulary: " + ", ".join(snapped))
            self.count("snapped")
        crisp = False
        try:
            crisp = bool(self.crisp_fn(text)) if self.crisp_fn else False
        except Exception:  # noqa: BLE001
            pass
        if conf is not None and conf < floor and not crisp and len(text.split()) >= 2 and self.cfg.get("voice.confirm_unsure", True):
            self.count("unsure")
            self.pending = (text, self.now())
            return Outcome(text, True, f"Sorry, I didn't catch that clearly. Did you say: {text}?", notes)
        self.last = (text, self.now())
        return Outcome(text, False, "", notes)

    def pending_reply(self, text: str) -> str | None:
        """While waiting for 'did you say ...?': 'yes' -> the sentence to run; 'no' -> ''; anything else -> None (a new request)."""
        if not self.pending:
            return None
        said, ts = self.pending
        if self.now() - ts > 30:
            self.pending = None
            return None
        t = text.strip().rstrip(".!?")
        if YES.match(t):
            self.pending = None
            self.count("confirmed")
            self.last = (said, self.now())
            return said
        if NO.match(t):
            self.pending = None
            self.count("rejected")
            return ""
        self.pending = None                                   # you just said something else: that is the new request
        return None

    def correction(self, text: str) -> str | None:
        """'no, I said open firefox' -> learns (what it last heard -> open firefox) and returns the corrected sentence."""
        m = CORRECTION.match(text.strip().rstrip(".!?"))
        if not m:
            return None
        said = m.group(1).strip()
        base = self.pending or self.last
        if base and self.now() - base[1] < 90:
            self.learn(base[0], said)
        self.pending = None
        self.last = (said, self.now())
        return said
