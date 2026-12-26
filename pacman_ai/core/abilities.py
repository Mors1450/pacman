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


def highlights(registry) -> str:
    """Describe only individual capabilities backed by tools registered in this installation."""
    names = set(registry.names())
    groups = []

    desktop = []
    if "app.open" in names:
        desktop.append("open installed apps")
    if "screen.agent" in names:
        desktop.append("inspect and operate the desktop")
    if "window.arrange" in names:
        desktop.append("arrange supported windows")
    if desktop:
        groups.append(("Desktop", desktop))

    files = []
    if "fs.search" in names:
        files.append("find files in permitted folders")
    if "fs.read" in names:
        files.append("read files")
    if "fs.write" in names:
        files.append("create and edit files")
    if "fs.copy" in names or "fs.move" in names:
        files.append("copy or move files")
    if files:
        groups.append(("Files", files))

    web = []
    if "browser.search" in names:
        web.append("search the web")
    if "browser.open" in names:
        web.append("open websites")
    if "research.run" in names:
        web.append("produce sourced research")
    if web:
        groups.append(("Web", web))

    coding = []
    if "code.build" in names:
        coding.append("create project files and run their tests")
    if "dev.scan_project" in names:
        coding.append("inspect a codebase for issues")
    if "dev.test" in names:
        coding.append("run project tests")
    if coding:
        groups.append(("Coding", coding))

    if names.intersection({"voice.doctor", "mic.autoconfig", "voice.speaker_status"}):
        groups.append(("Voice diagnostics", ["check supported microphone and speech configuration"]))
    if names.intersection({"media.control", "media.now", "music.play", "music.control"}):
        groups.append(("Music", ["control supported playback and check the current track"]))
    if names.intersection({"calendar.today", "calendar.upcoming", "reminder.add", "reminder.list"}):
        groups.append(("Calendar and reminders", ["check calendar entries and manage reminders"]))
    if names.intersection({"memory.add", "memory.search", "memory.about_me"}):
        groups.append(("Memory", ["save and retrieve information you ask me to remember"]))
    if names.intersection({"autopilot.start", "autopilot.status", "mission.start", "mission.status"}):
        groups.append(("Background work", ["run background jobs and report their actual progress"]))
    if names.intersection({"evolve.run", "evolve.status"}):
        groups.append(("Self-improvement", ["run diagnostics and bounded self-improvement checks"]))
    if "image.generate" in names:
        groups.append(("Images", ["generate images when the image service is configured"]))

    lines = ["Here are the capabilities registered in this Pakman installation:"]
    for label, items in groups:
        lines.append(f"- **{label}**: " + "; ".join(items) + ".")
    lines.append("A registered tool can still depend on a configured model, installed app, external service or permission. I'll report missing dependencies and failed actions honestly.")
    lines.append(f"To inspect exact tools and arguments, say \"list every ability\". There are {len(names)} registered tools.")
    return "\n".join(lines)


def catalog(registry, limit_per_group: int = 40) -> str:
    """Everything Pakman can do, grouped by area, one line each."""
    groups: dict[str, list] = {}
    for t in registry.all():
        groups.setdefault(t.name.split(".")[0], []).append(t)
    lines = [f"There are {sum(len(v) for v in groups.values())} registered tools. Here is the catalog, by area:"]
    for g in sorted(groups):
        names = ", ".join(sorted(t.name.split(".", 1)[-1] for t in groups[g])[:limit_per_group])
        lines.append(f"- {g}: {names}")
    lines.append("Registered tools may still depend on a configured model, installed app, external service or permission. I will report missing dependencies or failures honestly.")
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
