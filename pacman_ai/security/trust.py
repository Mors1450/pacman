"""Path trust classification for content read into model context.

Pakman is a Windows desktop application. Files in the user's Downloads folder are
untrusted input even when they are physically inside the user profile; paths outside
the profile are also untrusted. Resolve paths before containment checks so traversal
and symlink escapes fail closed.
"""
from __future__ import annotations

import os
from pathlib import Path


def _is_within(path: Path, root: Path) -> bool:
    """Return True when path is root or a descendant, respecting platform path rules."""
    try:
        common = os.path.commonpath((str(path), str(root)))
    except (OSError, ValueError):
        return False
    return os.path.normcase(common) == os.path.normcase(str(root))


def is_untrusted_path(path: str | os.PathLike, *, home: str | os.PathLike | None = None,
                      downloads: str | os.PathLike | None = None) -> bool:
    """Classify a file path without trusting string-prefix or separator assumptions."""
    profile = Path(home or Path.home()).expanduser().resolve()
    downloads_root = Path(downloads).expanduser() if downloads is not None else profile / "Downloads"
    downloads_root = downloads_root.resolve()
    candidate = Path(path).expanduser()
    # Keep the normalized lexical location as well as the resolved target: a file
    # presented from Downloads remains untrusted even if it is a symlink into Documents.
    lexical = Path(os.path.abspath(str(candidate)))
    resolved = candidate.resolve()
    if _is_within(lexical, downloads_root) or _is_within(resolved, downloads_root):
        return True
    return not _is_within(resolved, profile)
