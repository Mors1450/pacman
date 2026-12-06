"""The instant path: simple, unambiguous commands never wait for a language model.

"what time is it", "volume to 40", "pause the music", "what's 15% of 240", "open firefox" are already understood by the
rule-based intent parser (core/offline.py). Sending them through an LLM costs several full prompt evaluations (tens of
seconds on a CPU) for the same answer. So when the parser is sure AND the tool is on this short allowlist, PacMan just runs
the tool - through the normal registry, so the Guardian, approvals, taint rules, audit log and emergency stop all still apply.

Anything not on the list, anything long or multi-part, and anything that has pictures attached goes to the model as before.
`DIRECT` is the same idea one step later: when the MODEL picks one of these tools and it succeeds with a short result, that
result is the answer (no second model call just to read it back to you)."""
from __future__ import annotations

import re

# crisp, short-output, read-or-reversible tools. (Nothing that writes files, runs shell commands, sends mail or browses.)
FAST_TOOLS = frozenset({
    "system.time", "system.volume", "system.brightness", "system.info", "system.lock", "system.screen_off", "system.processes",
    "music.control", "music.play", "media.control", "service.go", "math.calc", "math.convert", "math.solve", "math.stats",
    "app.open", "app.close", "app.focus", "app.running", "mouse.position", "clipboard.get",
    "window.show_desktop", "window.arrange", "window.workspace",
    "note.add", "note.list", "reminder.add", "reminder.list", "goal.list", "calendar.today", "calendar.upcoming",
    "focus.start", "focus.stop", "focus.status", "activity.now", "voice.speaker_status", "pacman.quit",
    "disk.usage", "phrases.learn", "phrases.suggest", "phrases.list", "phrases.forget", "backup.auto_run", "backup.auto_status", "crm.followups", "crm.pipeline", "crm.deals", "crm.customer", "digest.weekly", "speed.report", "mode.set", "mode.status", "hardware.check", "audit.self", "briefing.run",
    "style.set", "style.show", "style.reset", "tone.status", "tone.report", "tone.forget", "tone.enable", "dialog.repeat", "dialog.forget",
    "diag.last", "diag.slow", "diag.recent", "nudges.status", "nudges.unmute", "presence.status", "wakefree.set",
    "autopilot.start", "autopilot.status", "autopilot.checkpoints", "autopilot.cancel",
    # v4.1: more of the everyday ones skip the model too (the Guardian still decides anything that needs asking, e.g. turning Wi-Fi off)
    "screen.capture", "voice.doctor", "briefing.run", "files.search", "memory.search", "memory.about_me", "mic.autoconfig", "voice.read_last", "person.birthdays", "system.dnd", "voice.quiet", "clipboard.copy_last", "abilities.list", "dev.fix_screen", "system.wifi", "system.bluetooth", "note.search",
    "image.generate", "image.show", "pakman.whats_new", "weather.get", "briefing.night", "reminder.cancel", "system.cancel_shutdown", "clipboard.set", "app.list", "window.show_desktop",
})
DIRECT = FAST_TOOLS | {"news.headlines", "mission.status", "plan.status", "health.report", "mood.report", "security.status"}

_MULTI = re.compile(r"\b(?:and then|then|after that|afterwards|also|and also|, and)\b|;", re.I)
MAX_PROMPT = 140
MAX_ANSWER = 700


def plan(prompt: str, intent, have=None) -> dict | None:
    """Return {'tool','args'} when this request can skip the model, else None. `intent` is offline.intent."""
    t = (prompt or "").strip()
    if not t or len(t) > MAX_PROMPT or _MULTI.search(t):
        return None
    try:
        it = intent(t)
    except Exception:  # noqa: BLE001 - a parser bug must never block a request
        return None
    if not it or it.get("tool") not in FAST_TOOLS or (have is not None and it["tool"] not in have):
        return None
    args = it.get("args")
    return {"tool": it["tool"], "args": args if isinstance(args, dict) else {}, "say": it.get("say", "")}


def direct_ok(tool: str, output: str, n_steps: int) -> bool:
    """May the model's first tool result be the final answer as-is?"""
    return n_steps == 1 and tool in DIRECT and 0 < len((output or "").strip()) <= MAX_ANSWER
