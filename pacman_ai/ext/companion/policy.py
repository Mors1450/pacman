"""What a REMOTE request (your phone: the LAN companion page or the Telegram bot) may do.

The Guardian decides risk exactly as for a request typed at the PC. This module only makes that decision STRICTER when the
request came from a remote device; it can never make anything more permissive:

 * REMOTE_DENY - never runs from a remote device, even with an approval: raw shell/code execution (terminal.run, sandbox.*,
   git.run, ...), administrator/UAC jobs (admin.*), secrets (vault.*), changes to Pakman's own code, and tools that would
   store work to run LATER under the PC's own identity (schedules, triggers, background jobs, protocols, missions). Those
   last ones are denied because they would launder a remote request into a local one.
 * Everything at risk level 1 or more, plus the privacy-sensitive reads in REMOTE_ASK, needs a FRESH approval on the phone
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
                        "plan.", "dev.", "git.")
REMOTE_DENY = frozenset({
    "terminal.run", "code.build", "site.build", "pacman.quit", "exam.run", "selftest.run", "tools.selftest",
    "history.enable", "activity.enable", "voice.enroll", "voice.guest", "wakefree.set", "web.login",
    "phrases.learn", "alias.set", "kb.watch", "files.add_folder", "repo.watch", "diag.bundle",
})
# privacy-sensitive READS: even at risk 0 the phone must confirm each one (what's on the screen, the camera, the clipboard, mail...)
REMOTE_ASK_PREFIXES = ("camera.", "screen.", "clipboard.", "history.", "activity.", "lecture.", "mail.", "message.", "eyes.",
                       "vision.", "image.text", "doc.read", "web.session_read", "browser.page", "browser.read_all", "browser.snap")


def remote_denied(tool: str) -> bool:
    return tool in REMOTE_DENY or tool.startswith(REMOTE_DENY_PREFIXES)


def needs_fresh_approval(tool: str, level: int) -> bool:
    """Remote requests may READ freely (risk 0) unless it's private; every CHANGE (risk >= 1) is confirmed on the phone."""
    return level >= 1 or tool.startswith(REMOTE_ASK_PREFIXES)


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
