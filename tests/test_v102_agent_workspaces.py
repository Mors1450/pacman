"""Persistent, isolated specialist workspaces."""
import os
import stat
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from pacman_ai.core.specialists import Scope, get
from pacman_ai.core.workspaces import Workspaces


class AgentWorkspaceTests(unittest.TestCase):
    def test_mission_creates_shared_and_per_agent_folders(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(42)

            self.assertTrue((root / "shared").is_dir())
            self.assertTrue((root / "agents" / "software_engineer").is_dir())
            self.assertTrue((root / "agents" / "research_agent").is_dir())

    def test_agents_get_separate_folders_and_no_raw_shared_access(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(7)
            engineer = manager.agent_paths(root, "software_engineer")
            researcher = manager.agent_paths(root, "research_agent")

            # shared/ is written only by the artifact store (core/artifacts.py): no agent gets raw access to it
            self.assertNotIn(str(root / "shared"), engineer)
            self.assertNotIn(str(root / "shared"), researcher)
            self.assertTrue((root / "shared").is_dir())
            self.assertIn("software_engineer", engineer[0])
            self.assertIn("research_agent", researcher[0])
            self.assertNotEqual(engineer[0], researcher[0])

    def test_scope_limits_agent_to_own_workspace_only(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(8)
            paths = manager.agent_paths(root, "software_engineer")
            scope = Scope(get("software_engineer"), paths=paths, workspace=str(root))

            self.assertEqual(scope._path_problem({"path": str(Path(paths[0]) / "main.py")}), "")
            self.assertIn("outside", scope._path_problem({"path": str(root / "shared" / "handoff.txt")}))   # only via artifact.publish
            self.assertIn("outside", scope._path_problem({"path": str(root / "agents" / "research_agent" / "private.txt")}))
            self.assertIn("YOUR PRIVATE WORKSPACE", scope.prompt_block())
            self.assertIn("artifact.publish", scope.prompt_block())

    def test_explicit_external_folder_grants_remain_available(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Workspaces(Path(temp) / "workspaces").ensure_mission(80)
            external = Path(temp) / "user-approved-project"
            external.mkdir()
            paths = Workspaces.agent_paths(root, "software_engineer", extra=[external])
            self.assertIn(str(external.resolve()), paths)

    def test_extra_grant_cannot_expose_another_agents_private_folder_or_shared(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Workspaces(Path(temp) / "workspaces").ensure_mission(81)
            for forbidden in (root / "agents" / "research_agent", root / "shared", root / "agents", root, root.parent):
                with self.subTest(forbidden=forbidden):
                    with self.assertRaisesRegex(ValueError, "cannot expose another agent"):
                        Workspaces.agent_paths(root, "software_engineer", extra=[forbidden])

    def test_a_broad_grant_works_but_never_reaches_other_agents(self):
        """Owner request 2026-12-18 ('make it auto so I click less'): granting a big folder that CONTAINS Pakman's workspaces
        (e.g. the whole profile) is accepted, and every path inside the workspace tree except the agent's own folder is refused."""
        from pacman_ai.core import specialists as SP
        with tempfile.TemporaryDirectory() as temp:
            root = Workspaces(Path(temp) / "data" / "workspaces").ensure_mission(83)
            broad = Path(temp)                                                  # contains the whole workspace tree
            project = broad / "my project"
            project.mkdir()
            paths = Workspaces.agent_paths(root, "software_engineer", extra=[broad])
            self.assertIn(str(broad.resolve()), paths)
            sc = SP.Scope(SP.get("software_engineer"), paths=paths, workspace=str(root))
            own = root / "agents" / "software_engineer" / "notes.md"
            self.assertEqual(sc._path_problem({"path": str(project / "main.py")}), "")      # the granted project folder: fine
            self.assertEqual(sc._path_problem({"path": str(own)}), "")                       # its own workspace: fine
            for other in (root / "agents" / "research_agent" / "x.md", root / "shared" / "artifacts" / "a", root / "agents",
                          root.parent / "mission-9" / "agents" / "software_engineer" / "y"):
                with self.subTest(other=other):
                    self.assertIn("inside Pakman's agent workspaces", sc._path_problem({"path": str(other)}))
            alias = broad / "sneaky"
            try:
                alias.symlink_to(root / "agents" / "research_agent", target_is_directory=True)
            except (OSError, NotImplementedError):
                return
            self.assertIn("inside Pakman's agent workspaces", sc._path_problem({"path": str(alias / "x.md")}))   # links resolve first

    def test_external_symlink_grant_cannot_alias_another_agents_private_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Workspaces(Path(temp) / "workspaces").ensure_mission(82)
            alias = Path(temp) / "approved-alias"
            try:
                alias.symlink_to(root / "agents" / "research_agent", target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlinks are unavailable: {exc}")
            with self.assertRaisesRegex(ValueError, "cannot expose another agent"):
                Workspaces.agent_paths(root, "software_engineer", extra=[alias])

    def test_reused_mission_number_never_inherits_stale_files(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(3, marker="3:100.0")
            (root / "agents" / "software_engineer" / "old.txt").write_text("from an older mission 3")
            again = manager.ensure_mission(3, marker="3:100.0")                     # same mission: files kept
            self.assertTrue((again / "agents" / "software_engineer" / "old.txt").exists())
            fresh = manager.ensure_mission(3, marker="3:999.0")                     # data reset: a NEW mission 3
            self.assertFalse((fresh / "agents" / "software_engineer" / "old.txt").exists())
            stale = [p for p in (Path(temp) / "workspaces").iterdir() if p.name.startswith("mission-3.stale-")]
            self.assertEqual(len(stale), 1)
            self.assertTrue((stale[0] / "agents" / "software_engineer" / "old.txt").exists())   # moved aside, not deleted

    def test_scope_checks_common_path_parameter_aliases(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(12)
            paths = manager.agent_paths(root, "software_engineer")
            scope = Scope(get("software_engineer"), paths=paths, workspace=str(root))
            allowed = Path(paths[0]) / "project"
            denied = root / "agents" / "research_agent" / "private.txt"

            for key in ("file_path", "directory", "dir", "working_dir", "working_directory",
                        "project_path", "repo_path", "target_path", "source_path",
                        "destination_path", "input_path", "output_path", "folder_path"):
                with self.subTest(key=key):
                    self.assertEqual(scope._path_problem({key: str(allowed)}), "")
                    self.assertIn("outside", scope._path_problem({key: str(denied)}))

    def test_scope_rejects_traversal_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(13)
            paths = manager.agent_paths(root, "software_engineer")
            scope = Scope(get("software_engineer"), paths=paths, workspace=str(root))
            own = Path(paths[0])
            private = root / "agents" / "research_agent"
            traversal = own / ".." / "research_agent" / "private.txt"
            self.assertIn("outside", scope._path_problem({"path": str(traversal)}))

            link = own / "external"
            try:
                link.symlink_to(private, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlinks are unavailable: {exc}")
            self.assertIn("outside", scope._path_problem({"path": str(link / "private.txt")}))

    def test_workspace_boundary_rejects_non_symlink_reparse_points(self):
        # Windows mount points and other reparse points may not report as symlinks
        # or junctions. They must still be rejected at the workspace boundary.
        info = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        with patch("pacman_ai.core.workspaces.os.lstat", return_value=info):
            self.assertTrue(Workspaces._is_link_like(Path("synthetic-reparse-point")))

    def test_workspace_boundary_fails_closed_when_metadata_cannot_be_read(self):
        with patch("pacman_ai.core.workspaces.os.lstat", side_effect=PermissionError("denied")):
            self.assertTrue(Workspaces._is_link_like(Path("uninspectable-boundary")))

    def test_unknown_agent_and_invalid_mission_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(temp)
            with self.assertRaises(ValueError):
                manager.ensure_mission(0)
            manager.ensure_mission(1)
            with self.assertRaises(ValueError):
                manager.agent_paths(manager.mission_root(1), "not_a_real_agent")

    def test_agent_workspace_rejects_symlink_into_another_agents_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(9)
            engineer = root / "agents" / "software_engineer"
            researcher = root / "agents" / "research_agent"
            engineer.rmdir()
            try:
                engineer.symlink_to(researcher, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlinks are unavailable: {exc}")

            with self.assertRaisesRegex(ValueError, "links or junctions"):
                manager.agent_paths(root, "software_engineer")

    def test_agent_workspace_rejects_symlinked_shared_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(10)
            shared = root / "shared"
            shared.rmdir()
            target = root / "agents" / "research_agent"
            try:
                shared.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlinks are unavailable: {exc}")

            with self.assertRaisesRegex(ValueError, "links or junctions"):
                manager.agent_paths(root, "software_engineer")

    def test_agent_paths_rejects_symlinked_agents_root(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = Workspaces(Path(temp) / "workspaces")
            root = manager.ensure_mission(11)
            agents = root / "agents"
            moved = root / "agents-original"
            agents.rename(moved)
            try:
                agents.symlink_to(root / "shared", target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlinks are unavailable: {exc}")

            with self.assertRaisesRegex(ValueError, "links or junctions"):
                manager.agent_paths(root, "software_engineer")

    def test_default_root_uses_local_appdata(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp}):
                os.environ.pop("PACMAN_HOME", None)                 # (restored by patch.dict)
                manager = Workspaces()
                self.assertEqual(manager.base, (Path(temp) / "PakMan" / "Workspaces").resolve())

    def test_separate_data_folder_keeps_its_own_workspaces(self):
        """Tests and portable runs (PACMAN_HOME) never write into the real %LOCALAPPDATA%\\PakMan\\Workspaces."""
        with tempfile.TemporaryDirectory() as local, tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"LOCALAPPDATA": local, "PACMAN_HOME": home}):
                self.assertEqual(Workspaces().base, (Path(home) / "Workspaces").resolve())


if __name__ == "__main__":
    unittest.main()
