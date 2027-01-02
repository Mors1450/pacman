"""What a CLOUD provider may see. Local models (Ollama, LM Studio) get everything; a cloud provider gets the request and the
conversation, but by default NOT what Pakman knows about you: memories, preferences, past requests, goals, lessons, your
documents (knowledge base), recipes, and your PC's details. brain.cloud_share_context = true sends them (your choice).
Secrets are redacted either way (util.redact)."""
from __future__ import annotations

import os
import re

PRIVATE_HEADS = ("USER PREFERENCES", "RELEVANT MEMORIES", "SIMILAR PAST REQUESTS", "ACTIVE GOALS", "KNOWLEDGE BASE",
                 "LESSONS LEARNED", "PROVEN RECIPES", "FRONT WINDOW")


def messages_for_cloud(messages: list[dict]) -> list[dict]:
    """The conversation as a cloud provider gets it: same turns, with API keys and Vault secrets redacted (util.redact)."""
    from ..util import redact
    return [dict(m, content=redact(m["content"])) if isinstance(m.get("content"), str) else m for m in messages]


def private_blocks(sections: list[str]) -> list[str]:
    return [s for s in sections if s.startswith(PRIVATE_HEADS)]


def for_cloud(system: str, blocks: list[str], cfg) -> tuple[str, int]:
    """(system prompt a cloud provider may see, number of private blocks removed)."""
    from ..util import redact
    removed = 0
    if not cfg.get("brain.cloud_share_context", False):
        for b in blocks or []:
            if b and b in system:
                system = system.replace(b + "\n", "", 1) if (b + "\n") in system else system.replace(b, "", 1)
                removed += 1
        system = re.sub(r" PC: [^\n]*?\.(?= The user likes|\n|$)", "", system, count=1)       # the machine line from context.py
        home = os.path.expanduser("~")
        if home and len(home) > 3:
            system = system.replace(home, "~")
    return redact(system), removed


def label(name: str, backend, cfg) -> dict:
    """Plain-language privacy label for one provider: what leaves this PC, where it goes, and what is held back.
    Derived from the real request path (core/router.complete + for_cloud above), not from marketing text."""
    from urllib.parse import urlparse
    from . import catalog
    kind = getattr(backend, "kind", "local")
    if kind == "offline":
        return {"level": "local", "leaves_pc": False, "summary": "Built-in rules on this PC. Nothing is sent anywhere."}
    host = ""
    try:
        host = urlparse(str(getattr(backend, "base_url", "") or getattr(backend, "URL", ""))).hostname or ""
    except ValueError:
        host = ""
    if kind == "local":
        where = f" ({host})" if host and host not in ("localhost", "127.0.0.1", "::1") else ""
        return {"level": "local", "leaves_pc": False, "host": host or "this PC",
                "summary": f"Runs on this PC{where}. Your requests, conversation, memories and files never leave your computer."}
    share = bool(cfg.get("brain.cloud_share_context", False))
    sent = ["your request", "the conversation so far", "Pakman's instructions and tool list"]
    held = [] if share else ["memories and preferences", "documents (knowledge base)", "past requests and lessons", "PC details and your user folder path"]
    if share:
        sent.append("memories, documents and PC details (you turned sharing on)")
    region = catalog.region(name)
    return {"level": "cloud", "leaves_pc": True, "host": host, "region": region, "sent": sent, "withheld": held,
            "summary": (f"Sends {', '.join(sent)} to {catalog.label(name)}" + (f" ({host})" if host else "") +
                        (f", processed in {region}" if region else "") + ". " +
                        ("Held back: " + ", ".join(held) + ". " if held else "") +
                        "API keys and secrets stored in the Vault are redacted from everything sent. Pictures you attach are sent when you ask about them. "
                        "Used only when Mode is Hybrid or Cloud and paid calls are allowed.")}
