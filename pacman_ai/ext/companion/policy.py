"""What a REMOTE request (your phone: the LAN companion page or the Telegram bot) may do.

The Guardian decides risk exactly as for a request typed at the PC. This module only makes that decision STRICTER when the
request came from a remote device; it can never make anything more permissive:

 * REMOTE_DENY - never runs from a remote device, even with an approval: raw shell/code execution (terminal.run, sandbox.*,
   git.run, ...), administrator/UAC jobs (admin.*), secrets (vault.*), changes to Pakman's own code, and tools that would
   store work to run LATER under the PC's own identity (schedules, triggers, background jobs, protocols, missions). Those
   last ones are denied because they would launder a remote request into a local one.
 * Everything at risk level 2 or more, plus the private/desktop-driving tools in REMOTE_ASK_PREFIXES, needs a FRESH approval on the phone
   of that exact action (bound to one request id and the argument digest, with an expiry). Remembered "always allow"
   grants, `allow` permission policies and the autonomy setting are ignored for remote requests.
 * Risk 3 (HIGH) stays blocked from the phone unless `phone.allow_high` is turned on at the PC; even then it is a fresh
   per-action approval. Risk 4 is denied by the Guardian for everyone.
"""
from __future__ import annotations

import hashlib
import json

REMOTE_SOURCES = frozenset({"phone", "companion"})

REMOTE_DENY_PREFIXES = ("admin.", "sandbox.", "vault.", "self.", "evolve.", "selftrain.", "skillpack.", "plugin.", "integration.",
                        "backup.restore", "trigger.", "schedule.", "overnight.", "bg.", "protocol.", "autopilot.", "mission.",
                        "plan.", "dev.", "git.", "logins.")
REMOTE_DENY = frozenset({
    "terminal.run", "code.build", "site.build", "pacman.quit", "exam.run", "selftest.run", "tools.selftest",
    "history.enable", "activity.enable", "voice.enroll", "voice.guest", "wakefree.set", "web.login",
    "phrases.learn", "alias.set", "kb.watch", "files.add_folder", "repo.watch", "diag.bundle",
})
# read-only status inside the denied families: "how's my mission going?" from the phone is fine
REMOTE_READ_OK = frozenset({"mission.status", "plan.status", "bg.list", "schedule.list", "trigger.list", "overnight.list",
                            "overnight.show", "autopilot.status", "autopilot.checkpoints", "evolve.status", "selftrain.status",
                            "plugin.list", "integration.list", "skillpack.list", "protocol.list", "logins.list"})
# never need a phone confirmation by prefix (public web reads): still subject to the risk-level rule
REMOTE_FREE = frozenset({"browser.search", "browser.fetch"})
# Confirmed on the phone whatever their risk level: private READS (screen, camera, clipboard, mail, history...) and actions that
# drive the desktop or reach the outside world (input, windows, apps, files, browser, messages, calls, purchases, smart home, power).
REMOTE_ASK_PREFIXES = ("camera.", "screen.", "clipboard.", "history.", "activity.", "lecture.", "mail.", "message.", "eyes.",
                       "vision.", "image.text", "doc.read", "web.session_read", "browser.", "app.", "mouse.", "ui.", "kb.ingest",
                       "window.", "fs.", "file.", "calls.", "telephony.", "shop.", "home.", "system.power", "system.lock",
                       "system.wifi", "system.bluetooth", "system.settings", "contacts.", "memory.forget", "phone.push")


def remote_denied(tool: str) -> bool:
    if tool in REMOTE_READ_OK:
        return False
    return tool in REMOTE_DENY or tool.startswith(REMOTE_DENY_PREFIXES)


def needs_fresh_approval(tool: str, level: int) -> bool:
    """Medium risk and up, plus everything private or desktop-driving, is confirmed on the phone. Low-risk everyday things
    (volume, music, a note, a reminder, the weather) run straight away, as they would at the PC."""
    return level >= 2 or (tool.startswith(REMOTE_ASK_PREFIXES) and tool not in REMOTE_FREE)


def can_approve_remotely(tool: str, level: int, cfg) -> tuple[bool, str]:
    """May a remote device approve this action at all (for its own requests or for one waiting at the PC)?"""
    if remote_denied(tool):
        return False, f"'{tool}' can't be run or approved from the phone (do it at the PC)"
    if level >= 4:
        return False, "blocked for everyone"
    if level >= 3 and not cfg.get("phone.allow_high", False):
        return False, f"'{tool}' is high-risk and not allowed from the phone (do it at the PC)"
    return True, ""


def adjust(tool: str, decision, cfg):
    """Make a Guardian Decision stricter for a remote request. Returns a new Decision (or the same one)."""
    from ...security.guardian import Decision
    if decision.verdict == "deny":
        return decision
    if remote_denied(tool):
        return Decision("deny", max(decision.level, 3), f"'{tool}' is never run from a remote device (no remote shell, admin, "
                                                        "secrets or deferred jobs); do it at the PC")
    ok, why = can_approve_remotely(tool, decision.level, cfg)
    if not ok:
        return Decision("deny", decision.level, why)
    if needs_fresh_approval(tool, decision.level):
        return Decision("ask", decision.level, decision.reason + " (remote request: confirm this exact action on your phone)")
    return decision


def args_digest(tool: str, args: dict | None) -> str:
    """A short fingerprint of the exact action, so an approval can't be reused for different arguments."""
    blob = json.dumps({"tool": str(tool), "args": args or {}}, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]
