"""Isolated, persistent working directories for PakMan missions and specialist agents.

Workspaces live under the current Windows user's LocalAppData. Each mission has a
private folder for each specialist and a shared/ folder that only the artifact store
(core/artifacts.py) writes to: agents never get raw file access to shared/ or to another
agent's folder; they publish, discover and read deliverables through the store, which
hashes, records and verifies them. A marker file ties each mission folder to the mission
record that created it, so a reused mission number (after a data reset) never inherits
stale files: the old folder is moved aside.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from .agent_team import ROLE_BY_ID


class Workspaces:
    """Create and resolve safe per-mission, per-agent Windows workspaces."""

    @staticmethod
    def _is_link_like(path: Path) -> bool:
        """Reject symlinks and every Windows reparse point at isolation boundaries."""
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return False
        except OSError:
            # If an isolation boundary cannot be inspected, fail closed.
            return True
        if stat.S_ISLNK(info.st_mode):
            return True
        # Junctions, mount points and other Windows reparse points are not always
        # reported as ordinary symlinks. Reject the whole reparse-point class.
        attrs = getattr(info, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction):
            try:
                return bool(is_junction())
            except OSError:
                return True
        return False

    def __init__(self, base: str | os.PathLike | None = None):
        if base is None and os.environ.get("PACMAN_HOME"):      # a separate data folder (tests, portable runs) keeps its own workspaces
            base = Path(os.environ["PACMAN_HOME"]) / "Workspaces"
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

    def ensure_mission(self, mission_id: int, marker: str | None = None) -> Path:
        root = self.mission_root(mission_id)
        if marker is not None and root.exists() and not self._is_link_like(root):
            tag = root / ".mission"
            try:
                old = tag.read_text(encoding="utf-8").strip()
            except OSError:
                old = ""
            if old != str(marker):                    # a different (older) mission used this number: keep its files, aside
                import time as _t
                import uuid as _u
                root.rename(root.with_name(f"{root.name}.stale-{int(_t.time())}-{_u.uuid4().hex[:6]}"))
        root.mkdir(parents=True, exist_ok=True)
        if self._is_link_like(root) or not root.resolve().is_relative_to(self.base):
            raise ValueError("mission workspace escaped the managed workspace root")
        shared = root / "shared"
        shared.mkdir(exist_ok=True)
        if self._is_link_like(shared) or not shared.resolve().is_relative_to(root.resolve()):
            raise ValueError("shared workspace escaped the mission workspace")
        agents = root / "agents"
        agents.mkdir(exist_ok=True)
        if self._is_link_like(agents) or not agents.resolve().is_relative_to(root.resolve()):
            raise ValueError("agent directory escaped the mission workspace")
        for role_id in ROLE_BY_ID:
            folder = agents / role_id
            folder.mkdir(exist_ok=True)
            if self._is_link_like(folder) or not folder.resolve().is_relative_to(root.resolve()):
                raise ValueError("agent workspace escaped the mission workspace")
        if marker is not None:
            tag = root / ".mission"
            if not tag.exists():
                tag.write_text(str(marker), encoding="utf-8")
        return root.resolve()

    @staticmethod
    def agent_paths(root: str | os.PathLike, role_id: str, extra: tuple | list | None = None) -> tuple[str, ...]:
        if role_id not in ROLE_BY_ID:
            raise ValueError(f"unknown specialist workspace: {role_id}")

        # Do not resolve a role folder before checking it: a symlink from one agent's
        # directory to another agent's directory would still be "inside" the mission
        # root and would otherwise defeat the per-agent isolation boundary.
        raw_base = Path(root).expanduser()
        if Workspaces._is_link_like(raw_base):
            raise ValueError("mission workspace root cannot be a link or junction")
        base = raw_base.resolve()
        candidates = (
            base / "agents",
            base / "agents" / role_id,
            base / "shared",
        )
        resolved = []
        for path in candidates:
            if Workspaces._is_link_like(path):
                raise ValueError("agent workspace directories cannot be links or junctions")
            target = path.resolve()
            if not target.is_relative_to(base):
                raise ValueError("agent workspace path escaped its mission root")
            if not target.is_dir():
                raise ValueError("agent workspace directory is missing")
            resolved.append(target)

        agents_root, agent, _shared = resolved
        if agent.parent != agents_root:
            raise ValueError("agent workspace is not directly inside the agents directory")
        values = [str(agent)]                         # shared/ is reached only through the artifact store (core/artifacts.py)
        for granted in (extra or ()):
            extra_path = Path(granted).expanduser().resolve()
            # Explicit user grants may add folders outside this mission. They must
            # never override the private-agent boundary inside this mission: doing
            # so would let a specialist inherit another role's folder or shared/.
            # A grant INSIDE Pakman's workspace tree (another agent, shared/, a mission folder, the Workspaces folder itself) is
            # refused. A broad grant that merely CONTAINS that tree (e.g. the whole user profile - %LOCALAPPDATA% lives in it) is
            # accepted so the owner doesn't have to pick narrow folders: Scope._path_problem then refuses every path inside the
            # workspace tree except this agent's own folder, so the grant still can't expose other agents' files.
            ws_root = base.parent
            if extra_path.is_relative_to(ws_root) and not extra_path.is_relative_to(agent):
                raise ValueError("an explicit folder grant cannot expose another agent's private workspace or shared mission data")
            values.append(str(extra_path))
        # Preserve order while removing duplicates.
        return tuple(dict.fromkeys(values))
