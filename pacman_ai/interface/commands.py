"""Slash commands shared by the chat REPL and the dashboard. handle() returns text to display,
None if the line is not a command, or QUIT."""
from __future__ import annotations

import json
import time

from ..util import iso

QUIT = "__QUIT__"

HELP = """PacMan commands
  just type naturally - "open firefox", "research quantum batteries", "remind me at 5pm to call mom"
  /status            overall status          /sec        Guardian + security status
  /scan              security audit          /files      scan for suspicious files
  /alerts            open alerts             /ack        acknowledge all alerts
  /tasks             live + recent tasks     /cancel [id]  cancel a task (or all)
  /goals             active goals            /remind     list reminders
  /mem <query>       search memory           /remember <text>
  /good | /bad <why> feedback on the last answer (PacMan learns)    /skills  recipes it has learned   /dictate on|off   /hot [minutes]
  /tools [query]     find tools              /plugins    plugin status
  /audit             verify audit trail      /strategy   what's working   /mistakes  recurring errors
  /backup            snapshot PacMan         /clear      reset conversation
  /briefing          daily briefing   /shutup  stop talking         /voice on|off  voice + wake word       /estop      EMERGENCY STOP      /resume   lift emergency stop
  /quit"""


def handle(app, line: str) -> str | None:
    if not line.startswith("/"):
        return None
    cmd, _, arg = line[1:].partition(" ")
    cmd, arg = cmd.lower(), arg.strip()
    reg = app.registry
    call = lambda tool, **kw: _call(app, tool, kw)  # noqa: E731

    if cmd in ("quit", "exit", "q"):
        return QUIT
    if cmd in ("help", "h", "?"):
        return HELP
    if cmd == "status":
        return json.dumps(app.status_dict(), indent=1, default=str)
    if cmd in ("sec", "security"):
        return call("security.status")
    if cmd == "scan":
        return call("security.scan")
    if cmd == "files":
        return call("security.scan_files")
    if cmd == "alerts":
        return call("security.alerts")
    if cmd == "ack":
        return call("security.ack")
    if cmd == "tasks":
        rows = app.board.recent(12)
        return "\n".join(f"#{t.id:<3} {t.status:9} {t.elapsed:5.0f}s  {t.title}" for t in rows) or "no tasks yet"
    if cmd == "cancel":
        if arg.isdigit():
            return "cancelling" if app.board.cancel(int(arg)) else "no such running task"
        return f"cancelled {app.board.cancel_all()} task(s)"
    if cmd == "goals":
        return call("goal.list")
    if cmd == "remind":
        return call("reminder.list")
    if cmd == "mem":
        return call("memory.search", query=arg) if arg else "usage: /mem <query>"
    if cmd == "remember":
        return call("memory.add", text=arg) if arg else "usage: /remember <text>"
    if cmd == "good":
        return app.learning.feedback(1, arg)
    if cmd == "bad":
        last = (app.memory.episodes(1) or [{}])[0]
        return app.learning.feedback(-1, arg, last.get("prompt", ""), last.get("answer", ""))
    if cmd == "tools":
        return reg.find(arg) if arg else f"{len(reg.names())} tools: " + ", ".join(reg.names())
    if cmd == "plugins":
        return app.plugins.describe()
    if cmd == "audit":
        return call("audit.verify")
    if cmd == "strategy":
        return app.strategy.report()
    if cmd == "mistakes":
        return app.mistakes.report()
    if cmd == "backup":
        return call("backup.create")
    if cmd == "clear":
        app.orchestrator.reset()
        return "conversation cleared (memory is kept)"
    if cmd in ("dictate", "hot"):
        if not app.voice:
            return "turn voice on first: /voice on"
        route = {"dictate": {"on": "start dictation", "start": "start dictation", "off": "stop dictation", "stop": "stop dictation"},
                 "hot": {"off": "go to sleep", "stop": "go to sleep"}}[cmd]
        phrase = route.get(arg.split()[0] if arg else "", None) or ("stay awake for " + (arg or "10") + " minutes" if cmd == "hot" else "start dictation")
        app.voice.route(phrase)
        return f"{cmd}: {phrase}"
    if cmd == "skills":
        return app.skills.describe()
    if cmd in ("shutup", "quiet", "silence"):
        if app.voice:
            app.voice.shut_up()
        return "quiet."
    if cmd in ("briefing", "brief"):
        from ..core import briefing
        spoken, full = briefing.build(app)
        if app.voice and app.cfg.get("voice.speak_replies", True):
            app.voice.speak(spoken)
        return full
    if cmd == "estop":
        killed = app.guardian.emergency_stop("user command")
        n = app.board.cancel_all()
        return f"🛑 EMERGENCY STOP - killed {killed} process(es), cancelled {n} task(s). Type /resume when ready."
    if cmd == "resume":
        app.guardian.resume()
        return "✅ resumed - PacMan is active again"
    if cmd == "voice":
        if arg in ("on", "start"):
            return app.start_voice()
        if arg in ("off", "stop"):
            if app.voice:
                app.voice.stop()
            return "voice off"
        return "usage: /voice on|off"
    if cmd == "time":
        return iso(time.time())
    return f"unknown command /{cmd} - try /help"


def _call(app, tool: str, args: dict) -> str:
    from ..ext.registry import CallContext
    r = app.registry.call(tool, args, CallContext(approver=app.broker, source="user"))
    return r.output
