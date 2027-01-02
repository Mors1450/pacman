"""Permission policies per tool (allow / ask / deny, wildcards supported) plus session grants."""
from __future__ import annotations

import fnmatch
import threading


class Permissions:
    VALID = ("allow", "ask", "deny")

    def __init__(self, cfg):
        self.cfg = cfg
        self._grants: set[str] = set()
        self._lock = threading.Lock()

    def policy(self, tool: str) -> str | None:
        table = self.cfg.section("permissions")
        if tool in table:
            return table[tool]
        best = None
        for pat, pol in table.items():
            if "*" in pat and fnmatch.fnmatch(tool, pat):
                if best is None or len(pat) > len(best[0]):
                    best = (pat, pol)
        return best[1] if best else None

    def set(self, pattern: str, policy: str) -> None:
        if policy not in self.VALID:
            raise ValueError(f"policy must be one of {self.VALID}")
        self.cfg.section("permissions")[pattern] = policy
        self.cfg.save()

    def unset(self, pattern: str) -> None:
        self.cfg.section("permissions").pop(pattern, None)
        self.cfg.save()

    def all(self) -> dict:
        return dict(self.cfg.section("permissions"))

    def grant(self, tool: str) -> None:
        with self._lock:
            self._grants.add(tool)

    def has_grant(self, tool: str) -> bool:
        with self._lock:
            return tool in self._grants

    def granted(self) -> list[str]:
        """Tools you said 'don't ask again' for in this session."""
        with self._lock:
            return sorted(self._grants)

    def clear_grants(self) -> None:
        with self._lock:
            self._grants.clear()
