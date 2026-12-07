"""Operating modes: how Pakman approaches things right now. Switch by voice: "developer mode", "research mode", "safe mode", "normal mode".

A mode changes three real things: which tools are offered first (so prompts stay small and the model picks better), a short instruction
added to the model's prompt, and how many steps it may take. `safe` is different: it is enforced by the Guardian - only read-only tools
(level 0) run at all, so nothing on the PC changes (the emergency stop and leaving safe mode still work)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Mode:
    name: str
    blurb: str
    boost: tuple = ()
    note: str = ""
    max_steps: int = 0          # 0 = use brain.max_steps


MODES = {m.name: m for m in (
    Mode("normal", "everyday assistant", (), ""),
    Mode("developer", "write, run, debug and test code", ("fs", "terminal", "git", "dev", "code", "repo"),
         "MODE: developer. Read the code before changing it, make small changes, RUN the tests, and report only what you verified.", 18),
    Mode("research", "dig into a topic with sources", ("browser", "research", "memory", "doc", "note", "news"),
         "MODE: research. Use several sources, say which claims rest on one source, separate facts from guesses, and cite URLs.", 16),
    Mode("operator", "drive apps, windows and the screen", ("app", "window", "screen", "ui", "mouse", "clipboard", "service", "media"),
         "MODE: operator. Prefer structured routes (app launch, service.go, window and UI-element tools) over blind clicking; confirm the result on screen.", 16),
    Mode("sysadmin", "inspect and maintain this machine", ("system", "terminal", "disk", "service", "security", "backup", "audit"),
         "MODE: system administration. Inspect before changing, prefer read-only checks, explain each change, keep backups.", 16),
    Mode("learning", "study and explain", ("deck", "study", "lecture", "learn", "note", "math", "research"),
         "MODE: learning. Explain step by step, check understanding, and offer practice questions.", 12),
    Mode("safe", "read-only: nothing on the PC can change", ("system", "fs", "memory", "note"),
         "MODE: SAFE. You may only look and answer. Do not attempt anything that changes files, apps or settings.", 8),
)}
ALIASES = {"dev": "developer", "coding": "developer", "code": "developer", "default": "normal", "everyday": "normal", "computer": "operator",
           "computer operator": "operator", "system": "sysadmin", "admin": "sysadmin", "system administration": "sysadmin",
           "study": "learning", "read only": "safe", "read-only": "safe", "emergency": "safe"}
SAFE_ALLOWED = frozenset({"estop.trigger", "estop.status", "mode.set", "mode.status", "pacman.quit"})


def resolve(name: str) -> Mode | None:
    n = (name or "").strip().lower().removesuffix(" mode").strip()
    n = ALIASES.get(n, n)
    return MODES.get(n)


def current(cfg) -> Mode:
    return MODES.get(str(cfg.get("mode.current", "normal")), MODES["normal"])


def set_mode(cfg, name: str) -> str:
    m = resolve(name)
    if not m:
        return "Modes: " + ", ".join(MODES) + "."
    cfg.set("mode.current", m.name)
    return f"{m.name.capitalize()} mode: {m.blurb}."


def status(cfg) -> str:
    m = current(cfg)
    return f"Current mode: {m.name} ({m.blurb}). Available: " + ", ".join(MODES) + "."
