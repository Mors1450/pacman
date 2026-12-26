"""The instant path: simple, unambiguous commands never wait for a language model.

"what time is it", "volume to 40", "pause the music", "what's 15% of 240", "open firefox" are already understood by the
rule-based intent parser (core/offline.py). Sending them through an LLM costs several full prompt evaluations (tens of
seconds on a CPU) for the same answer. So when the parser is sure AND the tool is on this short allowlist, Pakman just runs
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
    "focus.start", "focus.stop", "focus.status", "activity.now", "activity.status", "activity.enable", "activity.pause", "voice.speaker_status", "pacman.quit",
    "disk.usage", "phrases.learn", "phrases.suggest", "phrases.list", "phrases.forget", "backup.auto_run", "backup.auto_status", "crm.followups", "crm.pipeline", "crm.deals", "crm.customer", "digest.weekly", "speed.report", "mode.set", "mode.status", "hardware.check", "audit.self", "briefing.run", "status.report", "overnight.queue",
    "style.set", "style.show", "style.reset", "tone.status", "tone.report", "tone.forget", "tone.enable", "dialog.repeat", "dialog.forget",
    "diag.last", "diag.slow", "diag.recent", "nudges.status", "nudges.unmute", "nudges.why", "presence.status", "wakefree.set",
    "autopilot.start", "autopilot.status", "autopilot.checkpoints", "autopilot.cancel", "mission.status", "evolve.run",
    # v4.1: more of the everyday ones skip the model too (the Guardian still decides anything that needs asking, e.g. turning Wi-Fi off)
    "screen.capture", "voice.doctor", "briefing.run", "files.search", "memory.search", "memory.about_me", "mic.autoconfig", "voice.read_last", "person.birthdays", "system.dnd", "voice.quiet", "clipboard.copy_last", "abilities.list", "dev.fix_screen", "system.wifi", "system.bluetooth", "note.search",
    "image.generate", "image.show", "pakman.whats_new", "weather.get", "briefing.night", "reminder.cancel", "system.cancel_shutdown", "clipboard.set", "app.list", "window.show_desktop",
    # v4.2.x: "pull up ___" and friends were waiting for the model (slow) although the parser already knew exactly what to do
    "browser.pullup", "browser.search", "browser.google", "browser.open", "image.pullup", "maps.open", "media.now", "files.latest_download",
    "app.open_path", "app.open_many", "news.headlines", "translate", "eyes.explain", "eyes.get", "audio.check", "system.theme", "window.side_by_side", "price.get", "sports.score", "sports.set_team",
    # device control: read-only listings, plus keep/undo of a trial display change (they must not wait for a model: the change reverts in 20 s)
    "display.list", "display.keep", "display.undo", "window.to_display", "layout.list", "layout.restore", "layout.save", "audio.devices", "audio.test_tone",
    "bluetooth.devices", "printer.list", "printer.jobs", "scanner.list", "camera.list", "mic.privacy", "storage.drives", "storage.recycle_bin",
})
DIRECT = FAST_TOOLS | {"news.headlines", "mission.status", "autopilot.status", "autopilot.checkpoints", "evolve.run", "plan.status", "health.report", "mood.report", "security.status"}

_MULTI = re.compile(r"\b(?:and then|then|after that|afterwards|also|and also|, and)\b|;", re.I)
MAX_PROMPT = 140
MAX_ANSWER = 700


_WEB = {"browser.pullup", "browser.search", "browser.google"}
_PERSONAL = re.compile(r"\b(?:my|mine|our|inside|folders?|files?|computer|pc|laptop|desktop|drive|documents?|downloads?)\b", re.I)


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
    if it["tool"] in _WEB and _PERSONAL.search(str((args or {}).get("query", ""))):
        return None                                   # "show me what's inside my folder" is about YOUR stuff, not the web: let the model decide
    out = {"tool": it["tool"], "args": args if isinstance(args, dict) else {}, "say": it.get("say", "")}
    if it.get("normalized"):
        out["normalized"] = it["normalized"]          # the typo-fixed reading that was understood (shown with the answer)
    return out


# "play drake and pull up the weather": split only where the next words start a new command, so
# "a photo of salt and pepper" or "play rock and roll" stay one request.
_VERB = (r"(?:open|close|quit|play|pause|stop|skip|resume|pull up|bring up|show(?: me)?|turn|set|mute|unmute|remind me|what'?s|what is|"
         r"what are|tell me|give me|take a|lock|search|google|look up|find|make|generate|draw|read|put on|start|launch|go to|check|"
         r"switch|minimi[sz]e|maximi[sz]e|volume|next|previous|how(?:'s| is| much| many)|directions|navigate|translate|send|note|add|"
         r"remember|forget|install|uninstall|download|delete|remove|run|write|clean|organi[sz]e|copy|move|rename|save|type|"
         r"list|summari[sz]e|let me know|find out|which windows|what windows)\b")
_SPLIT = re.compile(r"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|;\s*|\s+and\s+then\s+|\s+then\s+|\s+and\s+(?:also\s+)?|\s+also\s+)(?=" + _VERB + ")", re.I)
MAX_PARTS = 4


def split(prompt: str) -> list[str]:
    parts = [p.strip(" ,.;") for p in _SPLIT.split((prompt or "").strip())]
    return [p for p in parts if p]


def plan_many(prompt: str, intent, have=None) -> list[dict] | None:
    """Several instant commands in one sentence -> one plan each (in order), or None if any part needs the model."""
    t = (prompt or "").strip()
    if not t or len(t) > 260:
        return None
    parts = split(t)
    if not 2 <= len(parts) <= MAX_PARTS:
        return None
    plans = []
    for part in parts:
        p = plan(part, intent, have)
        if p is None:
            return None
        plans.append(p)
    if whole_wins(t, intent, plans):
        return None
    return plans


def whole_wins(prompt: str, intent, plans: list[dict] | None = None) -> bool:
    """'open youtube and find a video to play' / 'open spotify and play drake' are ONE request: when every part uses the
    same action that the whole sentence already understands, the whole sentence wins."""
    try:
        whole = intent(prompt)
    except Exception:  # noqa: BLE001
        return False
    if not whole:
        return False
    if plans is None:
        plans = [intent(p) for p in split(prompt)]
    return all(p and p.get("tool") == whole.get("tool") for p in plans)


def direct_ok(tool: str, output: str, n_steps: int) -> bool:
    """May the model's first tool result be the final answer as-is?"""
    limit = 8000 if tool in {"autopilot.status", "autopilot.checkpoints", "mission.status"} else MAX_ANSWER
    return n_steps == 1 and tool in DIRECT and 0 < len((output or "").strip()) <= limit
