"""Plain text chat in a PowerShell or Command Prompt window, for when you just want to type."""
from __future__ import annotations

import readline  # noqa: F401  (enables arrow-key editing and history in input())
import shutil
import sys
import textwrap

from ..security.approvals import CLIApprover
from . import commands

C = {"dim": "\033[2m", "cyan": "\033[96m", "green": "\033[92m", "yellow": "\033[93m", "red": "\033[91m", "bold": "\033[1m", "off": "\033[0m"}
BANNER = r"""
  ____            __  __
 |  _ \ __ _  ___|  \/  | __ _ _ __
 | |_) / _` |/ __| |\/| |/ _` | '_ \
 |  __/ (_| | (__| |  | | (_| | | | |
 |_|   \__,_|\___|_|  |_|\__,_|_| |_|   v2
"""


SEV_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


def run_chat(app) -> None:
    color = sys.stdout.isatty()
    c = (lambda k: C[k]) if color else (lambda k: "")
    approver = CLIApprover(app.permissions)

    def on_event(ev):
        k = ev["kind"]
        if k == "assistant_say":
            print(f"{c('dim')}  … {ev['text']}{c('off')}")
        elif k == "tool_start":
            print(f"{c('dim')}  ⚙ {ev['summary'][:100]}{c('off')}")
        elif k == "alert":
            if SEV_ORDER.get(str(ev.get("sev")), 0) < SEV_ORDER.get(str(app.cfg.get("ui.console_alert_min", "high")), 3):
                return                                  # medium/low alerts are kept in the Security tab, not printed over your conversation
            print(f"\n{c('red')}🛡  [{ev['sev'].upper()}] {ev['source']}: {ev['message']}{c('off')}")
        elif k == "reminder":
            print(f"\n{c('yellow')}⏰ Reminder: {ev['text']}{c('off')}")
        elif k == "background_done":
            print(f"\n{c('cyan')}✔ background task finished: {ev['prompt']}\n   {ev['result'][:200]}{c('off')}")
        elif k == "research_progress":
            print(f"{c('dim')}  🔎 {ev['text']}{c('off')}")
    app.bus.subscribe(on_event)

    print(c("cyan") + BANNER + c("off"))
    s = app.status_dict()
    print(f"  brain: {app.router.active_label()}   guardian: {s['guardian']['level']}   tools: {s['tools']}   sandbox: {app.sandbox.mode}")
    print(f"  {c('dim')}type naturally, or /help. Ctrl-D to leave.{c('off')}\n")
    if app.router.active_label() == "offline":
        print(f"  {c('yellow')}No AI model connected - running in offline command mode. "
              f"Connect one: install Ollama, or `pacman-ai setup`.{c('off')}\n")

    while True:
        try:
            line = input(f"{c('green')}you ›{c('off')} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        out = commands.handle(app, line)
        if out == commands.QUIT:
            break
        if out is not None:
            print(out + "\n")
            continue
        try:
            res = app.ask(line, approver=approver)
        except KeyboardInterrupt:
            print(f"{c('yellow')}(interrupted){c('off')}")
            continue
        width = max(40, shutil.get_terminal_size().columns - 10)
        body = "\n".join(textwrap.fill(p, width) if len(p) > width and not p.startswith((" ", "-", "|", "#")) else p
                         for p in res.answer.splitlines())
        print(f"{c('cyan')}pacman ›{c('off')} {body}\n")
        if app.voice and app.cfg.get("voice.speak_replies", True):
            app.voice.speak(res.answer)
