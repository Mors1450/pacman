"""Code overlay: lets Pakman's self-improvement work in the packaged Windows app.

A packaged app's code is sealed inside the program; it can't be edited in place. Instead, improved versions of Pakman's own modules are
written to an OVERLAY folder in your data directory, and this loader makes Python prefer them over the sealed copy at the next start.
Safety: the protected modules (security layer, tool registry, vault, this loader, ...) can NEVER be overlaid, even if someone drops a file
there, and removing the overlay folder (or Rollback) returns Pakman to exactly the version you installed."""
from __future__ import annotations

import importlib.abc
import importlib.util
import sys
from pathlib import Path

from .dev.selfimprove import PROTECTED

NEVER = PROTECTED + ("overlay.py", "compat.py", "winapp/launcher.py")


def is_allowed(rel: str) -> bool:
    return not any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in NEVER)


class OverlayFinder(importlib.abc.MetaPathFinder):
    def __init__(self, root: Path):
        self.root = Path(root)

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("pacman_ai."):
            return None
        rel = fullname.split(".", 1)[1].replace(".", "/")
        for cand, pkg in ((self.root / "pacman_ai" / (rel + ".py"), False), (self.root / "pacman_ai" / rel / "__init__.py", True)):
            if cand.is_file():
                relpath = cand.relative_to(self.root / "pacman_ai").as_posix()
                if not is_allowed(relpath):
                    return None
                return importlib.util.spec_from_file_location(fullname, cand, submodule_search_locations=[str(cand.parent)] if pkg else None)
        return None


def install(root: Path) -> OverlayFinder | None:
    """Put the overlay first in line. Returns the finder (or None if there's nothing to do)."""
    root = Path(root)
    if not (root / "pacman_ai").is_dir():
        return None
    for f in sys.meta_path:
        if isinstance(f, OverlayFinder) and f.root == root:
            return f
    f = OverlayFinder(root)
    sys.meta_path.insert(0, f)
    return f


def files(root: Path) -> list[str]:
    base = Path(root) / "pacman_ai"
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*.py")) if base.is_dir() else []
