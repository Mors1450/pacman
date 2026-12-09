"""What a CLOUD provider may see. Local models (Ollama, LM Studio) get everything; a cloud provider gets the request and the
conversation, but by default NOT what Pakman knows about you: memories, preferences, past requests, goals, lessons, your
documents (knowledge base), recipes, and your PC's details. brain.cloud_share_context = true sends them (your choice).
Secrets are redacted either way (util.redact)."""
from __future__ import annotations

import os
import re

PRIVATE_HEADS = ("USER PREFERENCES", "RELEVANT MEMORIES", "SIMILAR PAST REQUESTS", "ACTIVE GOALS", "KNOWLEDGE BASE",
                 "LESSONS LEARNED", "PROVEN RECIPES", "FRONT WINDOW")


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
