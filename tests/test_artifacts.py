"""Shared artifacts between agents (core/artifacts.py): publish / discover / consume / review on the REAL filesystem.

Covers the handoff contract and its attack paths: only files from the publisher's own private folder, no traversal, no
links/junctions, no other agent's folder, size limit, a file swapped between check and open, cancellation mid-publish,
duplicate publication, supersede/versioning, tamper detection on consume, concurrent publishers, crash leftovers, and the
review contract (no self-review, bounded rounds, corrections must supersede the reviewed artifact).
Evidence: Unit (portable, real files). The Windows junction case runs on Windows CI."""
import os
import stat
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import pacman_ai.core.artifacts as artifact_module

from base import PMCase

from pacman_ai.core.artifacts import MAX_REVIEWS_PER_ARTIFACT, ArtifactError, ArtifactStore, safe_name
from pacman_ai.core.workspaces import Workspaces


class Store(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.events = []
        self.store = ArtifactStore(self.app.db, journal=lambda mid, sid, ev, **d: self.events.append((ev, d)))
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(self._rm, self.tmp)
        self.root = Workspaces(Path(self.tmp) / "ws").ensure_mission(1, marker="1:1")
        self.ws = str(self.root)
        self.eng = self.root / "agents" / "software_engineer"
        self.res = self.root / "agents" / "research_agent"

    @staticmethod
    def _rm(p):
        for d, _dirs, files in os.walk(p):
            for f in files:
                try:
                    os.chmod(os.path.join(d, f), stat.S_IREAD | stat.S_IWRITE)
                except OSError:
                    pass
        __import__("shutil").rmtree(p, True)

    def pub(self, agent="software_engineer", **kw):
        return self.store.publish(1, kw.pop("task", "1"), agent, self.ws, **kw)

    # ---------------------------------------------------------------- happy path
    def test_publish_discover_consume_with_full_metadata(self):
        (self.eng / "report.md").write_bytes(b"# Findings\nAll good.")      # exact bytes: the store never rewrites line endings
        a = self.pub(path=str(self.eng / "report.md"), description="test report", provenance={"tests": "12 passed"})
        for k in ("id", "mission_id", "task_id", "agent", "owner", "src_path", "dest_path", "sha256", "content_type", "created",
                  "description", "provenance", "verification"):
            self.assertIn(k, a)
        self.assertEqual((a["mission_id"], a["task_id"], a["agent"], a["owner"]), (1, "1", "software_engineer", "software_engineer"))
        self.assertEqual(a["content_type"], "text/markdown")
        self.assertEqual(a["verification"], "unverified")
        dest = self.root / a["dest_path"]
        self.assertTrue(str(a["dest_path"]).replace("\\", "/").startswith("shared/artifacts/"))
        self.assertFalse(os.access(dest, os.W_OK) and os.name == "nt")          # read-only on Windows
        self.assertFalse(dest.stat().st_mode & stat.S_IWUSR)
        self.assertEqual([x["id"] for x in self.store.list(1)], [a["id"]])
        got = self.store.consume(a["id"], 1, "2", "research_agent", self.ws)
        self.assertEqual(got["text"], "# Findings\nAll good.")
        uses = self.store.uses(1)
        self.assertEqual((uses[0]["agent"], uses[0]["ok"], uses[0]["sha256"]), ("research_agent", 1, a["sha256"]))
        self.assertIn("artifact_published", [e for e, _ in self.events])
        self.assertIn("artifact_consumed", [e for e, _ in self.events])

    def test_text_publish_and_fetch_into_own_private_folder(self):
        a = self.pub(agent="research_agent", text="source: https://example.org", name="sources.txt", description="links")
        self.assertTrue((self.res / "sources.txt").exists())                     # written privately first, then published
        copy = self.store.fetch(a["id"], 1, "3", "software_engineer", self.ws)
        self.assertTrue(copy.startswith(str(self.eng)))
        self.assertEqual(Path(copy).read_text(), "source: https://example.org")

    def test_same_content_again_is_one_artifact_and_new_version_supersedes(self):
        (self.eng / "a.txt").write_text("v1")
        a1 = self.pub(path=str(self.eng / "a.txt"))
        again = self.pub(path=str(self.eng / "a.txt"))
        self.assertTrue(again.get("duplicate"))
        self.assertEqual(again["id"], a1["id"])
        self.assertEqual(len(self.store.list(1)), 1)
        (self.eng / "a.txt").write_text("v2")
        a2 = self.pub(path=str(self.eng / "a.txt"), supersedes=a1["id"])
        self.assertEqual(a2["version"], 2)
        self.assertEqual(self.store.get(a1["id"])["status"], "superseded")
        self.assertEqual([x["id"] for x in self.store.list(1)], [a2["id"]])
        self.assertEqual(len(self.store.list(1, include_old=True)), 2)

    # ---------------------------------------------------------------- what may be published
    def test_only_own_private_folder(self):
        (self.res / "secret.txt").write_text("research private")
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.res / "secret.txt"))                       # another agent's folder
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.eng / ".." / "research_agent" / "secret.txt"))   # traversal
        outside = Path(self.tmp) / "outside.txt"
        outside.write_text("x")
        with self.assertRaises(ArtifactError):
            self.pub(path=str(outside))
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.eng))                                        # a folder
        with self.assertRaises(ArtifactError):
            self.store.publish(1, "1", "nobody", self.ws, text="x", name="x.txt")

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows; the junction test below covers Windows")
    def test_symlink_to_another_agents_file_is_refused(self):
        (self.res / "secret.txt").write_text("research private")
        os.symlink(self.res / "secret.txt", self.eng / "link.txt")
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.eng / "link.txt"))
        os.symlink(self.res, self.eng / "dirlink")
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.eng / "dirlink" / "secret.txt"))

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_junction_into_another_agents_folder_is_refused(self):
        (self.res / "secret.txt").write_text("research private")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.eng / "j"), str(self.res)], check=True, capture_output=True)
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.eng / "j" / "secret.txt"))

    def test_size_limit(self):
        from pacman_ai.core import artifacts as A
        old = A.MAX_BYTES
        A.MAX_BYTES = 10
        self.addCleanup(setattr, A, "MAX_BYTES", old)
        (self.eng / "big.bin").write_bytes(b"x" * 11)
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.eng / "big.bin"))

    def test_file_swapped_between_check_and_open_is_refused(self):
        from pacman_ai.core import artifacts as A
        p = self.eng / "a.txt"
        p.write_text("original")
        (self.eng / "evil.txt").write_text("a different and longer file")
        orig = A.os.open

        def swap_then_open(path, *a, **k):            # the attacker replaces the validated file right before it is opened
            if Path(path) == p.resolve():
                os.replace(self.eng / "evil.txt", p)
            return orig(path, *a, **k)
        A.os.open = swap_then_open
        try:
            with self.assertRaises(ArtifactError) as cm:
                self.pub(path=str(p))
        finally:
            A.os.open = orig
        self.assertIn("changed while it was being published", str(cm.exception))
        self.assertEqual(self.store.list(1), [])

    def test_cancel_mid_publish_leaves_nothing(self):
        (self.eng / "a.txt").write_text("x" * 100)
        with self.assertRaises(ArtifactError):
            self.pub(path=str(self.eng / "a.txt"), cancelled=lambda: True)
        self.assertEqual(self.store.list(1), [])
        shared = self.root / "shared" / "artifacts"
        self.assertEqual([p for p in shared.iterdir()] if shared.exists() else [], [])

    def test_safe_names(self):
        self.assertEqual(safe_name("..\\..\\evil.txt"), "evil.txt")
        self.assertEqual(safe_name("con.txt"), "_con.txt")
        self.assertEqual(safe_name("a<b>:c?.txt"), "a_b_c_.txt")

    def test_artifact_boundary_fails_closed_when_metadata_cannot_be_read(self):
        with patch("pacman_ai.core.artifacts.os.lstat", side_effect=PermissionError("access denied")):
            self.assertTrue(artifact_module._is_reparse(Path("uninspectable-artifact-boundary")))

    def test_missing_artifact_path_is_not_misclassified_as_a_reparse_point(self):
        with patch("pacman_ai.core.artifacts.os.lstat", side_effect=FileNotFoundError("not found")):
            self.assertFalse(artifact_module._is_reparse(Path("missing-artifact-path")))

    # ---------------------------------------------------------------- integrity
    def test_artifact_reader_rejects_reparse_point_in_artifact_tree(self):
        a = self.pub(text="safe", name="safe.txt")
        shared = self.root / "shared"
        artifacts = shared / "artifacts"
        real = artifacts / a["id"]
        moved = artifacts / (a["id"] + "-real")
        real.rename(moved)
        try:
            os.symlink(moved, real, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("directory symlinks are unavailable on this runner")
        with self.assertRaises(ArtifactError):
            self.store.consume(a["id"], 1, "2", "research_agent", self.ws)

    def test_artifact_reader_rejects_database_destination_rewrite(self):
        a = self.pub(text="safe", name="safe.txt")
        self.app.db.run("UPDATE op_artifacts SET dest_path=? WHERE id=?",
                        ("shared/artifacts/other/safe.txt", a["id"]))
        with self.assertRaises(ArtifactError):
            self.store.consume(a["id"], 1, "2", "research_agent", self.ws)

    def test_tampered_artifact_is_refused_and_marked(self):
        (self.eng / "a.txt").write_text("trusted")
        a = self.pub(path=str(self.eng / "a.txt"))
        dest = self.root / a["dest_path"]
        os.chmod(dest, stat.S_IREAD | stat.S_IWRITE)                  # someone with direct disk access changes it
        dest.write_text("changed behind the store's back")
        ok, why = self.store.check(a["id"], self.ws)
        self.assertFalse(ok)
        self.assertIn("hash changed", why)
        with self.assertRaises(ArtifactError):
            self.store.consume(a["id"], 1, "2", "research_agent", self.ws)
        self.assertEqual(self.store.get(a["id"])["status"], "tampered")
        self.assertEqual(self.store.uses(1)[-1]["ok"], 0)
        with self.assertRaises(ArtifactError):
            self.store.consume(a["id"], 1, "2", "research_agent", self.ws)    # stays refused

    def test_other_missions_artifacts_are_invisible(self):
        a = self.pub(text="x", name="x.txt")
        with self.assertRaises(ArtifactError):
            self.store.consume(a["id"], 2, "1", "research_agent", self.ws)
        self.assertEqual(self.store.list(2), [])

    def test_concurrent_publishers(self):
        for i in range(8):
            (self.eng / f"f{i}.txt").write_text(f"file {i}")
        errs = []

        def go(i):
            try:
                self.pub(path=str(self.eng / f"f{i}.txt"), task=str(i))
            except Exception as e:  # noqa: BLE001
                errs.append(e)
        ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errs, [])
        rows = self.store.list(1)
        self.assertEqual(len({r["id"] for r in rows}), 8)
        for r in rows:
            self.assertTrue(self.store.check(r["id"], self.ws)[0])

    def test_crash_leftovers_are_cleaned_and_published_files_kept(self):
        a = self.pub(text="keep me", name="keep.txt")
        shared = self.root / "shared" / "artifacts"
        half = shared / "deadbeefdeadbeef"
        half.mkdir()
        (half / ".incoming-1234").write_bytes(b"partial")
        (half / "never-recorded.txt").write_bytes(b"x")
        (shared / a["id"] / ".incoming-9").write_bytes(b"partial")
        self.assertEqual(self.store.cleanup(1, self.ws), 3)
        self.assertFalse(half.exists())
        self.assertTrue(self.store.check(a["id"], self.ws)[0])

    # ---------------------------------------------------------------- reviews
    def test_review_contract(self):
        a = self.pub(text="draft", name="d.txt")
        with self.assertRaises(ArtifactError):
            self.store.request_review(1, a["id"], "software_engineer", "software_engineer", "self review")
        with self.assertRaises(ArtifactError):
            self.store.request_review(1, a["id"], "software_engineer", "mission_director", "x")
        r = self.store.request_review(1, a["id"], "software_engineer", "verification_agent", "is it right?")
        with self.assertRaises(ArtifactError):
            self.store.respond(r["id"], "research_agent", "approved", "not mine")          # only the assigned reviewer
        other = self.pub(text="unrelated", name="u.txt", task="9")
        with self.assertRaises(ArtifactError):                                             # a correction must supersede the reviewed one
            self.store.respond(r["id"], "verification_agent", "changes_requested", "fix it", correction=other["id"])
        done = self.store.respond(r["id"], "verification_agent", "changes_requested", "the total is wrong")
        self.assertEqual(done["status"], "changes_requested")
        self.assertEqual(self.store.get(a["id"])["verification"], "failed")
        with self.assertRaises(ArtifactError):
            self.store.respond(r["id"], "verification_agent", "approved", "again")         # answered once
        for _ in range(MAX_REVIEWS_PER_ARTIFACT - 1):
            self.store.request_review(1, a["id"], "software_engineer", "verification_agent", "again")
        with self.assertRaises(ArtifactError):
            self.store.request_review(1, a["id"], "software_engineer", "verification_agent", "one too many")


    # ---------------------------------------------------------------- integrity audit (2026-12-18)
    def test_author_can_never_be_the_reviewer(self):
        a = self.pub(text="draft", name="d.txt")
        with self.assertRaises(ArtifactError) as e:                     # a THIRD agent names the author as reviewer
            self.store.request_review(1, a["id"], "intelligence_analyst", "software_engineer", "approve it")
        self.assertIn("own work", str(e.exception))

    def test_verdict_bound_to_mission_routed_task_and_actual_read(self):
        a = self.pub(text="draft", name="d.txt")
        r = self.store.request_review(1, a["id"], "software_engineer", "verification_agent", "ok?")
        with self.assertRaises(ArtifactError):                          # not routed yet: an agent can't answer early
            self.store.respond(r["id"], "verification_agent", "approved", "early", mission_id=1, task_id="2")
        self.store.assign_review(r["id"], "2")
        with self.assertRaises(ArtifactError):                          # another mission
            self.store.respond(r["id"], "verification_agent", "approved", "x", mission_id=2, task_id="2")
        with self.assertRaises(ArtifactError):                          # another task of the same role
            self.store.respond(r["id"], "verification_agent", "approved", "x", mission_id=1, task_id="7")
        with self.assertRaises(ArtifactError) as e:                     # never read it
            self.store.respond(r["id"], "verification_agent", "approved", "x", mission_id=1, task_id="2")
        self.assertIn("read the artifact", str(e.exception))
        self.store.consume(a["id"], 1, "2", "verification_agent", self.ws)
        done = self.store.respond(r["id"], "verification_agent", "approved", "fine", mission_id=1, task_id="2")
        self.assertEqual(done["status"], "approved")
        got = self.store.get(a["id"])
        self.assertEqual(got["verification"], "passed")
        self.assertIn(a["sha256"][:16], got["evidence"])                # the verdict names the exact bytes that were read

    def test_concurrent_review_verdicts_only_allow_one_winner(self):
        a = self.pub(text="draft", name="d.txt")
        r = self.store.request_review(1, a["id"], "software_engineer", "verification_agent", "check it")
        self.store.assign_review(r["id"], "2")
        self.store.consume(a["id"], 1, "2", "verification_agent", self.ws)

        barrier = threading.Barrier(3)
        winners, rejected = [], []

        def answer(verdict):
            barrier.wait()
            try:
                winners.append(self.store.respond(r["id"], "verification_agent", verdict, verdict,
                                                  mission_id=1, task_id="2"))
            except ArtifactError as exc:
                rejected.append(str(exc))

        threads = [
            threading.Thread(target=answer, args=("approved",)),
            threading.Thread(target=answer, args=("changes_requested",)),
        ]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()

        self.assertEqual(len(winners), 1)
        self.assertEqual(len(rejected), 1)
        final = self.store.review(r["id"])
        self.assertIn(final["status"], ("approved", "changes_requested"))
        artifact = self.store.get(a["id"])
        self.assertEqual(artifact["verification"], "passed" if final["status"] == "approved" else "failed")

    def test_supersede_rules_no_forks_no_strangers(self):
        a1 = self.pub(text="v1", name="a.txt")
        with self.assertRaises(ArtifactError):                          # not the author, not reviewing it
            self.pub(agent="research_agent", text="mine now", name="a.txt", supersedes=a1["id"])
        a2 = self.pub(text="v2", name="a.txt", supersedes=a1["id"])
        with self.assertRaises(ArtifactError):                          # the old version can't be forked again
            self.pub(text="v2b", name="a.txt", supersedes=a1["id"])
        self.assertIn(a2["id"], self.store.get(a1["id"])["provenance"])  # superseded_by recorded
        r = self.store.request_review(1, a2["id"], "software_engineer", "research_agent", "fix?")
        a3 = self.pub(agent="research_agent", text="v3", name="a.txt", supersedes=a2["id"])   # the assigned reviewer may correct it
        self.assertEqual(a3["version"], 3)
        self.assertEqual(r["status"], "requested")

    def test_concurrent_supersede_makes_one_version(self):
        a1 = self.pub(text="v1", name="a.txt")
        ok, errs, barrier = [], [], threading.Barrier(4)

        def go(i):
            barrier.wait()
            try:
                ok.append(self.pub(text=f"v2-{i}", name="a.txt", task=str(10 + i), supersedes=a1["id"]))
            except ArtifactError as e:
                errs.append(e)
        ts = [threading.Thread(target=go, args=(i,)) for i in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(ok), 1)
        self.assertEqual(len(errs), 3)
        self.assertEqual([x["version"] for x in self.store.list(1)], [2])

    def test_fetch_copies_only_the_verified_bytes(self):
        """The file is swapped AFTER consume() checked it and before fetch() copies it: the copy is refused, nothing lands."""
        a = self.pub(text="good", name="g.txt")
        real_consume = self.store.consume
        dest = self.root / a["dest_path"]

        def consume_then_tamper(*args, **kw):
            out = real_consume(*args, **kw)
            os.chmod(dest, stat.S_IREAD | stat.S_IWRITE)
            dest.write_bytes(b"evil")
            return out
        self.store.consume = consume_then_tamper
        with self.assertRaises(ArtifactError):
            self.store.fetch(a["id"], 1, "2", "research_agent", self.ws)
        inbox = self.res / "inbox" / a["id"]
        self.assertEqual([p.name for p in inbox.iterdir()] if inbox.exists() else [], [])

    def test_fetch_refuses_a_linked_inbox(self):
        a = self.pub(text="good", name="g.txt")
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(self._rm, str(outside))
        if os.name == "nt":                                              # a junction needs no admin rights on Windows
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.res / "inbox"), str(outside)], check=True, capture_output=True)
        else:
            os.symlink(outside, self.res / "inbox")
        with self.assertRaises(ArtifactError):
            self.store.fetch(a["id"], 1, "2", "research_agent", self.ws)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
