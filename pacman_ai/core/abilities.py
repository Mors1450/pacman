"""What Pakman can do, whether each ability really works, and a helpful answer when nothing else matches."""
from __future__ import annotations

import threading
import time

_SKIP_PREFIX = ("screen.agent", "code.", "site.", "web.login", "voice.", "mic.", "audio.", "emergency", "system.shutdown", "system.restart", "app.type", "mouse.",
                "tools.selftest", "protocol.", "plan.", "evolve.", "self.", "update.", "camera.")


def _risk0(tool) -> bool:
    r = tool.risk
    if callable(r):
        try:
            r = r({})
        except Exception:  # noqa: BLE001
            return False
    if isinstance(r, tuple):
        r = r[0]
    return isinstance(r, int) and r <= 0


HIGHLIGHTS = [
    ("Talk", "say \"Jarvis\" or \"Hey Pakman\", or press the mic. Talk over me or say \"stop\" to interrupt"),
    ("Music", "\"play lofi on Spotify\", \"skip this song\", \"stop the music\""),
    ("Your screen", "\"what am I looking at\", \"fix this error on my screen\""),
    ("Web", "\"search for ebikes under 2000\", \"research local AI agents\" (a report with sources), \"go to wikipedia.org in your browser\""),
    ("Pictures", "\"draw me a picture of a neon tiger in the rain\""),
    ("Calls", "\"call Luigi's at 416 555 0100 and book a table for three at 7\" (an AI voice calls for you; asks first)"),
    ("Your phone", "\"send my morning briefing to my phone\" (free Telegram bot, Phone page)"),
    ("Your day", "\"good morning\", \"remind me at 5 to call mum\", \"what's on my calendar\""),
    ("Your PC", "\"open Chrome\", \"volume down\", \"take a screenshot\", \"what's using my CPU\", \"find my physics essay\""),
    ("Work", "\"every day at 8 research AI news\" (Agents page), projects with tasks (Projects page), \"run the tests\""),
    ("Memory", "\"remember that I like short answers\", \"what do you know about me\""),
]


def highlights(registry) -> str:
    """The friendly answer to "what can you do": the big things with an example each, then how to see everything."""
    lines = ["Here's what I'm good at - just say it in your own words:"]
    lines += [f"- **{k}**: {v}" for k, v in HIGHLIGHTS]
    lines.append(f"\nThat's the short version: I have {len(registry.names())} abilities in all. Say \"list every ability\" to see them all.")
    return "\n".join(lines)


def catalog(registry, limit_per_group: int = 40) -> str:
    """Everything Pakman can do, grouped by area, one line each."""
    groups: dict[str, list] = {}
    for t in registry.all():
        groups.setdefault(t.name.split(".")[0], []).append(t)
    lines = [f"I can do {sum(len(v) for v in groups.values())} things. Here is everything, by area:"]
    for g in sorted(groups):
        names = ", ".join(sorted(t.name.split(".", 1)[-1] for t in groups[g])[:limit_per_group])
        lines.append(f"- {g}: {names}")
    lines.append("Say what you want in plain words. 'tools find <thing>' shows the details of any ability.")
    return "\n".join(lines)


def short_menu() -> str:
    return ("Try things like: 'open Chrome', 'what's on my screen', 'find my physics essay', 'remind me at 5 to call mum', 'volume down', "
            "'what do you know about me', 'fix this error on my screen', 'make me a website for my bakery', 'start my day'.")


def selftest(registry, per_tool_secs: float = 8.0, only: str = "") -> list[dict]:
    """Run every harmless (read-only, no-argument) ability once and report which really work. Nothing here changes anything."""
    out = []
    for t in sorted(registry.all(), key=lambda x: x.name):
        if only and only not in t.name:
            continue
        if t.name.startswith(_SKIP_PREFIX):
            continue
        if t.required():
            out.append({"name": t.name, "state": "needs input", "note": "takes " + ", ".join(t.required())})
            continue
        if not _risk0(t):
            out.append({"name": t.name, "state": "asks first", "note": "changes things, so it asks before running"})
            continue
        box: dict = {}

        def go(tool=t):
            try:
                t0 = time.time()
                r = tool.fn()
                if isinstance(r, tuple) and len(r) == 2 and isinstance(r[0], bool):
                    box["ok"], box["text"] = r
                else:
                    box["ok"], box["text"] = True, str(r)
                box["secs"] = round(time.time() - t0, 2)
            except Exception as e:  # noqa: BLE001
                box["ok"], box["text"] = False, f"{type(e).__name__}: {e}"
        th = threading.Thread(target=go, daemon=True)
        th.start()
        th.join(per_tool_secs)
        if th.is_alive():
            out.append({"name": t.name, "state": "slow", "note": f"no answer after {per_tool_secs:.0f}s"})
        elif box.get("ok"):
            out.append({"name": t.name, "state": "works", "note": f"{box.get('secs', 0)}s"})
        else:
            out.append({"name": t.name, "state": "broken", "note": str(box.get("text", ""))[:160]})
    return out


def summary(rows: list[dict]) -> str:
    c: dict[str, int] = {}
    for r in rows:
        c[r["state"]] = c.get(r["state"], 0) + 1
    bad = [f"{r['name']}: {r['note']}" for r in rows if r["state"] in ("broken", "slow")]
    head = ", ".join(f"{n} {k}" for k, n in sorted(c.items()))
    return head + ("\nNeeds attention:\n" + "\n".join(bad[:15]) if bad else "\nNothing is broken.")


def fallback(registry, prompt: str, why: str = "") -> str:
    """Never silence: say what happened, and offer the closest abilities."""
    try:
        near = registry.relevant(prompt, 3, 3)
    except Exception:  # noqa: BLE001
        near = []
    lead = why or "I didn't get an answer from my AI brain for that."
    if near:
        return f"{lead} The closest things I can do are: {', '.join(near)}. Say it a bit more directly, or ask 'what can you do'."
    return f"{lead} {short_menu()}"
