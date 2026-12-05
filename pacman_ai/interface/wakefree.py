"""Wake-word-free listening while you're at your desk - with a hard guard so the TV, a phone call or a roommate can't run your PC.

When `voice.wake_free` is on and presence says you're at the desk, PacMan hears you without "PacMan". Because that means it is also hearing
everything else said in the room, an utterance that arrived this way is only acted on if it is a CRISP COMMAND PacMan already understands
(volume up, what time is it, open spotify, stop...) and is short. Chatter, questions and anything the model would have to interpret are
silently ignored. Say "PacMan, ..." (or use the follow-up window after an answer) for anything else. If you enrolled your voice, requests
from other voices are rejected before this check ever runs."""
from __future__ import annotations

import re

MAX_WORDS = 10
ALWAYS = re.compile(r"(?i)^(?:stop|pause|quiet|be quiet|shut up|never ?mind|cancel|wait|hold on|enough|yes|no|yep|nope|approve|deny|cancel that)[.! ]*$")
# Things that are crisp but would be embarrassing or costly if a TV said them
NEVER_WITHOUT_WAKE = ("message.send", "mail.", "terminal.", "fs.write", "fs.delete", "system.power", "shop", "money.", "invoice.", "crm.deal", "autopilot.")


def accept(text: str, intent_fn, have: set[str]) -> tuple[bool, str]:
    t = (text or "").strip()
    if not t:
        return False, "empty"
    if ALWAYS.match(t):
        return True, "control word"
    if len(t.split()) > MAX_WORDS:
        return False, "too long to be a command (say 'PacMan' first)"
    try:
        it = intent_fn(t)
    except Exception:  # noqa: BLE001
        it = None
    if not it or it.get("tool") not in have:
        return False, "not a command I know (say 'PacMan' first)"
    tool = it["tool"]
    if tool.startswith(NEVER_WITHOUT_WAKE) or any(tool.startswith(p) for p in NEVER_WITHOUT_WAKE):
        return False, f"'{tool}' needs the wake word"
    return True, tool
