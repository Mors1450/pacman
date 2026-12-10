"""Isolated, persistent working directories for PakMan missions and specialist agents.

Workspaces live under the current Windows user's LocalAppData. Each mission has a
shared handoff folder and a separate folder for each specialist. Agents can exchange
artifacts through shared/, while their own folders remain isolated by default.
"""
from __future__ import annotations

import os
from pathlib import Path

from .agent_team import ROLE_BY_ID


class Workspaces:
    """Create and resolve safe per-mission, per-agent Windows workspaces."""

    def __init__(self, base: str | os.PathLike | None = None):
        if base is None:
            local = os.environ.get("LOCALAPPDATA")
            if not local:
                raise RuntimeError("LOCALAPPDATA is unavailable; cannot create a Windows workspace")
            base = Path(local) / "PakMan" / "Workspaces"
        self.base = Path(base).expanduser().resolve()

    @staticmethod
    def _mission_id(value: int) -> int:
        mid = int(value)
        if mid < 1:
            raise ValueError("mission id must be positive")
        return mid

    def mission_root(self, mission_id: int) -> Path:
        return self.base / f"mission-{self._mission_id(mission_id)}"

    def ensure_mission(self, mission_id: int) -> Path:
        root = self.mission_root(mission_id)
        root.mkdir(parents=True, exist_ok=True)
        if root.is_symlink() or not root.resolve().is_relative_to(self.base):
            raise ValueError("mission workspace escaped the managed workspace root")
        shared = root / "shared"
        shared.mkdir(exist_ok=True)
        if shared.is_symlink() or not shared.resolve().is_relative_to(root.resolve()):
            raise ValueError("shared workspace escaped the mission workspace")
        agents = root / "agents"
        agents.mkdir(exist_ok=True)
        for role_id in ROLE_BY_ID:
            folder = agents / role_id
            folder.mkdir(exist_ok=True)
            if folder.is_symlink() or not folder.resolve().is_relative_to(root.resolve()):
                raise ValueError("agent workspace escaped the mission workspace")
        return root.resolve()

    @staticmethod
    def agent_paths(root: str | os.PathLike, role_id: str, extra: tuple | list | None = None) -> tuple[str, ...]:
        if role_id not in ROLE_BY_ID:
            raise ValueError(f"unknown specialist workspace: {role_id}")
        base = Path(root).expanduser().resolve()
        shared = (base / "shared").resolve()
        agent = (base / "agents" / role_id).resolve()
        for path in (shared, agent):
            if not path.is_relative_to(base):
                raise ValueError("agent workspace path escaped its mission root")
        values = [str(agent), str(shared)]
        values.extend(str(Path(p).expanduser().resolve()) for p in (extra or ()))
        # Preserve order while removing duplicates.
        return tuple(dict.fromkeys(values))
