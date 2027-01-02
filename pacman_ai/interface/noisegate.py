"""Is this transcript really you asking for something, or the microphone hearing the room?

Measured on the owner's PC (chat log 2027-01-01): dozens of "🎤 the", "hm", "she", and a Whisper loop "what else can you do? what
else can you do? ..." x10. Each one was shown as if you had said it, armed a spoken "working on it", and - while Pakman was
talking - cancelled the request you had typed ("Okay, stopped."). Vosk turns noise into "the"; Whisper knew it was no speech,
but its "" made the old code fall back to Vosk's "the".

This gate runs on every utterance, in every listening mode, BEFORE anything is shown or spoken:
  - lone filler / noise words ("the", "hm", "uh", "she") are dropped,
  - a single word is dropped unless it is a real command ("pause", "stop", "louder", "next") or Pakman's parser knows it,
  - a scrap of up to three words that doesn't start like a request ('the awake', 'jc seki') is dropped,
  - when Whisper judged the audio to be no speech, Vosk's words are dropped unless they are a crisp known command,
  - a phrase repeated in a loop is collapsed to one copy.
Yes/no answers to a question Pakman asked are handled before this gate (voiceapprove / the hearing fixer)."""
from __future__ import annotations

import re

FILLER = {"the", "a", "an", "uh", "um", "umm", "uhm", "hm", "hmm", "hmmm", "huh", "mm", "mmm", "mhm", "ah", "ahh", "oh", "eh", "er",
          "erm", "and", "but", "so", "i", "it", "is", "of", "to", "in", "on", "he", "she", "they", "we", "you", "that", "this",
          "ya", "yo", "hey", "ha", "haha", "wow", "ooh", "ow", "uh-huh", "fuck", "shit", "damn", "what"}

# one word that IS a request on its own
SHORT_COMMANDS = {"stop", "pause", "play", "resume", "continue", "next", "skip", "previous", "back", "louder", "quieter", "mute",
                  "unmute", "cancel", "again", "repeat", "help", "screenshot", "undo", "enough", "quiet", "wait", "hello", "hi",
                  "thanks", "spotify", "youtube", "chrome", "notepad", "calculator", "weather", "time",
                  # answers to a question Pakman asked ("Should I delete it?") - the approval handler needs them
                  "yes", "yeah", "yep", "yup", "no", "nope", "nah", "sure", "okay", "ok", "confirm", "approve", "deny", "correct"}


# how real short requests start ("open notepad", "what time is it", "turn it up", "is it raining")
STARTERS = {"play", "open", "show", "find", "search", "what", "what's", "whats", "how", "who", "when", "where", "why", "which", "call",
            "tell", "set", "turn", "stop", "pause", "go", "give", "make", "close", "send", "remind", "read", "take", "check", "help",
            "can", "could", "would", "will", "please", "start", "draw", "pull", "look", "put", "add", "remember", "list", "explain",
            "write", "is", "are", "do", "does", "did", "i", "i'm", "my", "let's", "lets", "new", "create", "delete", "move", "copy",
            "save", "type", "click", "scroll", "switch", "minimize", "maximize", "mute", "unmute", "volume", "skip", "next", "previous",
            "resume", "continue", "repeat", "again", "undo", "cancel", "wait", "hey", "hi", "hello", "thanks", "thank", "good", "no",
            "yes", "yeah", "okay", "ok", "pakman", "pacman", "pac", "run", "build", "fix", "code", "translate", "define", "email",
            "text", "message", "schedule", "lock", "shut", "restart", "sleep", "screenshot", "record", "note", "download", "install"}


def words_of(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+(?:-[a-z0-9']+)?", (text or "").lower())


def collapse_repeats(text: str) -> str:
    """'what else can you do? what else can you do? what can you do? ...' -> 'what else can you do?'. A phrase of 1-8 words that
    repeats back-to-back three or more times is a speech-recognition loop, not you; it is kept once. Ordinary repetition
    ('very very good', 'no no no') is left alone when it is under three copies of a two-word-plus phrase."""
    t = (text or "").strip()
    if not t:
        return t
    # whole sentences repeated (the usual Whisper loop)
    parts = [p.strip() for p in re.split(r"(?<=[.?!])\s+", t) if p.strip()]
    if len(parts) >= 3:
        norm = [" ".join(words_of(p)) for p in parts]
        kept, last = [], None
        for p, n in zip(parts, norm):
            if n and (n == last or (last and (n in last or last in n) and len(n.split()) >= 2)):
                continue
            kept.append(p)
            last = n
        if len(kept) < len(parts):
            t = " ".join(kept)
    # a phrase repeated with no punctuation: "what can you do what can you do what can you do"
    w = t.split()
    for size in range(1, 9):
        i, out, changed = 0, [], False
        while i < len(w):
            chunk = [x.lower().strip(".,?!") for x in w[i:i + size]]
            reps = 1
            while chunk and [x.lower().strip(".,?!") for x in w[i + reps * size:i + (reps + 1) * size]] == chunk:
                reps += 1
            if reps >= 3 and len(chunk) == size:
                out.extend(w[i:i + size])
                i += reps * size
                changed = True
            else:
                out.append(w[i])
                i += 1
        if changed:
            w = out
    return " ".join(w)


def verdict(text: str, intent=None, whisper: str = "") -> tuple[bool, str]:
    """(keep, why). `intent(text)` is the offline parser (a dict or None); `whisper` is WhisperEars.last_verdict for this audio:
    'speech', 'no_speech', 'hallucination', or '' when Whisper didn't run."""
    words = words_of(text)
    if not words:
        return False, "no words"
    if all(w in FILLER for w in words) and not (len(words) == 1 and words[0] in SHORT_COMMANDS):
        return False, "only filler words"

    def crisp() -> bool:
        if intent is None:
            return False
        try:
            return bool(intent(text))
        except Exception:  # noqa: BLE001
            return False
    if whisper in ("no_speech", "hallucination") and not (len(words) <= 4 and crisp()):
        # nobody spoke: only a SHORT command Vosk heard cleanly survives ('pause the music'); a longer phrase that merely
        # contains a command word ('oh hello u fee camera' -> camera) is noise
        return False, f"Whisper heard no speech ({whisper})"
    if len(words) == 1 and words[0] not in SHORT_COMMANDS and not crisp():
        return False, "a single word that isn't a command"
    if len(words) <= 3 and words[0] not in STARTERS and not crisp():           # (yes/yeah/no start one: "yeah do it" answers a question)
        return False, "a short scrap that isn't a request"          # 'the awake', 'jc seki', 'yeah from it'
    return True, ""
