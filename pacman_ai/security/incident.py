"""'I think my PC has been hacked' (blueprint 428): a defensive incident checklist plus an evidence report, both read-only.

Pakman runs its read-only security checks (the PC security audit, open alerts, notable processes, listening ports and
connections, startup items, the audit-trail check). It saves what it found, timestamped, to one report file, and records the
file's SHA-256 in the audit log, so the evidence can later be shown to be unchanged. Then it gives the standard first steps.
It does NOT disconnect, kill, delete or change anything by itself: each of those is a separate request that asks first.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

CHECKS = (("PC security audit", "security.scan"), ("Open security alerts", "security.alerts"),
          ("Notable processes", "security.processes"), ("Listening ports (and who owns them)", "ports.list"),
          ("Network services and connections", "security.network"), ("Proxy settings (traffic redirection)", "net.proxy"),
          ("What starts at sign-in", "startup.list"),
          ("Pakman's audit trail", "audit.verify"))

STEPS = (
    "If you see connections or programs you don't recognise, disconnect from the internet now (Wi-Fi off or unplug the cable). "
    "Leave the PC on, so the evidence stays.",
    "Change important passwords (email first, then banking) from a DIFFERENT device you trust, and turn on two-step sign-in.",
    "Run a Microsoft Defender Offline scan: Windows Security > Virus & threat protection > Scan options > Microsoft Defender Offline scan.",
    "Look at the startup items and processes in the report. Anything unknown can be turned off: ask me and I'll show the exact item and ask first.",
    "If money or bank details may be involved, call your bank on the number on your card.",
    "Keep the report file. If you get help (a technician, your school or work IT), give them that file.",
)


def run(registry, folder: Path, audit=None, now: float | None = None) -> str:
    now = time.time() if now is None else now
    sections = []
    for title, tool in CHECKS:
        t = registry.get(tool)
        if t is None:
            sections.append((title, "(not available on this PC)"))
            continue
        try:
            out = str(t.fn())
        except Exception as e:  # noqa: BLE001 - one failed check must not hide the others; it's reported as failed
            out = f"(this check failed: {type(e).__name__}: {str(e)[:200]})"
        sections.append((title, out.strip() or "(nothing)"))
    stamp = time.strftime("%Y-%m-%d %H%M%S", time.localtime(now))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Incident report {stamp}.txt"
    body = [f"Pakman incident report - {time.strftime('%A %d %B %Y, %H:%M:%S', time.localtime(now))}",
            "Read-only checks. Nothing was changed, stopped or deleted.", ""]
    for title, out in sections:
        body += [f"== {title} ==", out, ""]
    body += ["== First steps ==", *[f"{i}. {s}" for i, s in enumerate(STEPS, 1)]]
    data = "\n".join(body).encode("utf-8")
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    if audit is not None:
        audit.log("incident_report", path=str(path), sha256=digest)
    failed = [t for t, o in sections if o.startswith("(this check failed")]
    out = ["I ran the read-only security checks and saved everything to:", f"  {path}", f"  (SHA-256 {digest[:16]}..., recorded in the audit log)"]
    if failed:
        out.append("These checks failed and are marked in the report: " + ", ".join(failed))
    out.append("What to do now:")
    out += [f"  {i}. {s}" for i, s in enumerate(STEPS, 1)]
    out.append("I haven't changed anything. Ask me to show suspicious processes, turn off a startup item or switch Wi-Fi off, and I'll ask before each one.")
    return "\n".join(out)
