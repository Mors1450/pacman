"""Shared artifacts: how PakMan's specialist agents hand work to each other inside one mission.

Every mission workspace (core/workspaces.py) has a private folder per agent and a shared folder. Agents work in their own
private folder; nothing appears in shared/ by itself. An agent PUBLISHES a deliverable, and only then can other agents in the
same mission discover and consume it - through this store, never by reading another agent's private folder.

What publishing does (atomic, validated, idempotent):
  1. the source must be a regular file inside the publishing agent's OWN private folder: no links, junctions or other
     reparse points anywhere under the workspace, no path traversal, no other agent's folder, at most MAX_BYTES;
  2. the file is opened once and checked to still be the same file that was validated (a swap between the check and the
     open is refused); its bytes are streamed into a temp file inside shared/artifacts/ while being hashed (SHA-256);
  3. the temp file is moved into place with an atomic rename, marked read-only, and only then recorded in SQLite
     (op_artifacts) with: unique artifact id, mission and task id, publishing agent and owner, original source path,
     safe destination, hash, content type, size, timestamp, description, provenance and verification state;
  4. publishing the same bytes again for the same mission/task/agent/name returns the existing artifact (a retried step
     does not create duplicates); a new version of a deliverable can supersede an older one (correction after review).

Consuming re-hashes the published file and refuses it if it no longer matches the recorded hash (it is then marked
'tampered' and journaled); every consumption is recorded (op_artifact_uses) with the hash that was actually read.

Reviews: an agent asks for one; the Mission Director (core/missionrt.py) routes it to the reviewing specialist as a new,
dependency-ordered task, and the reviewer answers with approve / changes_requested, optionally publishing a corrected
version that supersedes the original. Every artifact's content is UNTRUSTED DATA for every agent: it is handed over
inside <untrusted_content> markers and is never treated as instructions."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import stat
import threading
import time
import uuid
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
READ_CHARS = 20_000
MAX_REVIEWS_PER_ARTIFACT = 3
VERDICTS = ("approved", "changes_requested")


class ArtifactError(ValueError):
    pass


def _is_reparse(p: Path) -> bool:
    """Symlink, Windows junction or any other reparse point."""
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        # A genuinely absent path is handled by the caller's existence/type check.
        return False
    except OSError:
        # Permission errors and other inspection failures must never make an
        # isolation boundary look safe. Match core.workspaces._is_link_like().
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        return True
    is_junction = getattr(p, "is_junction", None)
    try:
        return bool(is_junction()) if callable(is_junction) else False
    except OSError:
        return True


def safe_name(name: str) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = re.sub(r"[^\w .\-()]+", "_", base).strip(" .")[:120]
    if not base or base in (".", ".."):
        base = "artifact"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", base):
        base = "_" + base
    return base


class ArtifactStore:
    def __init__(self, db, journal=None, bus=None, now=time.time):
        self.db, self.journal, self.bus, self.now = db, journal, bus, now
        self._lock = threading.RLock()
        db.script("""
        CREATE TABLE IF NOT EXISTS op_artifacts(id TEXT PRIMARY KEY, mission_id INTEGER, task_id TEXT, agent TEXT, owner TEXT,
            name TEXT, src_path TEXT, dest_path TEXT, sha256 TEXT, content_type TEXT, size INTEGER, created REAL,
            description TEXT DEFAULT '', provenance TEXT DEFAULT '{}', verification TEXT DEFAULT 'unverified',
            evidence TEXT DEFAULT '', status TEXT DEFAULT 'published', supersedes TEXT DEFAULT '', version INTEGER DEFAULT 1);
        CREATE INDEX IF NOT EXISTS op_artifacts_m ON op_artifacts(mission_id, status);
        CREATE TABLE IF NOT EXISTS op_artifact_uses(id INTEGER PRIMARY KEY, artifact_id TEXT, mission_id INTEGER, task_id TEXT,
            agent TEXT, sha256 TEXT, ok INTEGER, ts REAL);
        CREATE TABLE IF NOT EXISTS op_reviews(id INTEGER PRIMARY KEY, mission_id INTEGER, artifact_id TEXT, requested_by TEXT,
            reviewer TEXT, question TEXT, status TEXT DEFAULT 'requested', verdict_note TEXT DEFAULT '', correction TEXT DEFAULT '',
            task_id TEXT DEFAULT '', created REAL, updated REAL);
        """)

    # ------------------------------------------------------------------ helpers
    def _log(self, mid: int, event: str, **data) -> None:
        if self.journal:
            try:
                self.journal(mid, None, event, **data)
            except Exception:  # noqa: BLE001 - the artifact row is the record; the journal copy is best effort
                pass
        if self.bus:
            self.bus.publish("op_artifact", mission=mid, event=event, **{k: v for k, v in data.items() if isinstance(v, (str, int, float))})

    @staticmethod
    def _roots(workspace: str, agent: str) -> tuple[Path, Path, Path]:
        from .agent_team import ROLE_BY_ID
        if agent not in ROLE_BY_ID:
            raise ArtifactError(f"unknown agent '{agent}'")
        root = Path(workspace)
        if _is_reparse(root):
            raise ArtifactError("the mission workspace is a link or junction")
        root = root.resolve()
        private = root / "agents" / agent
        shared = root / "shared" / "artifacts"
        for p in (root / "agents", private, root / "shared"):
            if _is_reparse(p) or not p.is_dir():
                raise ArtifactError("the mission workspace is damaged (missing folder or a link where a folder belongs)")
        shared.mkdir(exist_ok=True)
        if _is_reparse(shared):
            raise ArtifactError("the shared artifact folder is a link or junction")
        return root, private, shared

    def _check_source(self, src: str, private: Path) -> Path:
        raw = Path(os.path.expanduser(str(src)))
        if not raw.is_absolute():
            raw = private / raw
        # walk every component under the private folder: no component may be a link/junction
        try:
            rel = Path(os.path.normpath(str(raw))).relative_to(private)
        except ValueError:
            raise ArtifactError("you can only publish files from your own private workspace folder") from None
        cur = private
        for part in rel.parts:
            if part in ("..", ""):
                raise ArtifactError("path traversal is not allowed")
            cur = cur / part
            if _is_reparse(cur):
                raise ArtifactError("links and junctions can't be published")
        real = cur.resolve()
        if not real.is_relative_to(private):
            raise ArtifactError("that file is outside your private workspace folder")
        st = os.lstat(real)
        if not stat.S_ISREG(st.st_mode):
            raise ArtifactError("only regular files can be published")
        if st.st_size > MAX_BYTES:
            raise ArtifactError(f"file is larger than {MAX_BYTES // (1024 * 1024)} MB")
        return real, st

    def _open_review(self, aid: str, reviewer: str, mid: int) -> bool:
        return bool(self.db.one("SELECT 1 FROM op_reviews WHERE artifact_id=? AND reviewer=? AND mission_id=? AND status IN ('requested','routed')",
                                (aid, reviewer, int(mid))))

    def read_by(self, aid: str, agent: str, task_id: str) -> bool:
        """Did `agent` read this exact artifact (hash-checked, intact) during task `task_id`? Verdicts need this evidence."""
        return bool(self.db.one("SELECT 1 FROM op_artifact_uses WHERE artifact_id=? AND agent=? AND task_id=? AND ok=1",
                                (aid, agent, str(task_id))))

    # ------------------------------------------------------------------ publish
    def publish(self, mission_id: int, task_id: str, agent: str, workspace: str, *, path: str = "", text: str | None = None,
                name: str = "", description: str = "", provenance: dict | None = None, supersedes: str = "",
                cancelled=None) -> dict:
        # One publication at a time (in this process), including the private write of a text deliverable: on Windows,
        # replacing a file that another publication has open fails with 'Access is denied' (two parallel steps of the same
        # role publishing the same name hit this on CI-Windows).
        with self._lock:
            return self._publish(mission_id, task_id, agent, workspace, path=path, text=text, name=name, description=description,
                                 provenance=provenance, supersedes=supersedes, cancelled=cancelled)

    def _publish(self, mission_id: int, task_id: str, agent: str, workspace: str, *, path: str = "", text: str | None = None,
                 name: str = "", description: str = "", provenance: dict | None = None, supersedes: str = "",
                 cancelled=None) -> dict:
        mid = int(mission_id)
        root, private, shared = self._roots(workspace, agent)
        if text is not None:                                     # convenience for agents without file tools: write it privately first
            if not name:
                raise ArtifactError("give the artifact a file name")
            data = str(text).encode("utf-8")
            if len(data) > MAX_BYTES:
                raise ArtifactError("text is too large")
            target = private / safe_name(name)
            tmp = target.with_name(target.name + f".{uuid.uuid4().hex[:8]}.tmp")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, target)
            path = str(target)
        if not path:
            raise ArtifactError("give a path (inside your private folder) or text to publish")
        src, before = self._check_source(path, private)          # `before` = the exact file that was validated
        name = safe_name(name or src.name)
        old = None
        with self._lock:
            if supersedes:                                       # checked under the lock: one linear version chain, no forks
                old = self.get(supersedes)
                if not old or old["mission_id"] != mid:
                    raise ArtifactError(f"artifact {supersedes} isn't in this mission")
                if old["status"] != "published":
                    raise ArtifactError(f"artifact {supersedes} is {old['status']}; correct its latest version instead")
                if old["agent"] != agent and not self._open_review(old["id"], agent, mid):
                    raise ArtifactError("only the author, or the agent reviewing it, can publish a new version of an artifact")
            fd = os.open(src, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
            try:
                opened = os.fstat(fd)
                if (opened.st_ino, opened.st_dev, opened.st_size) != (before.st_ino, before.st_dev, before.st_size) or not stat.S_ISREG(opened.st_mode):
                    raise ArtifactError("the file changed while it was being published; try again")
                aid = uuid.uuid4().hex[:16]
                folder = shared / aid
                folder.mkdir()
                tmp = folder / (".incoming-" + uuid.uuid4().hex[:8])
                h, size = hashlib.sha256(), 0
                try:
                    with os.fdopen(os.dup(fd), "rb") as fin, open(tmp, "xb") as fout:
                        while True:
                            if cancelled and cancelled():
                                raise ArtifactError("cancelled while publishing")
                            chunk = fin.read(1 << 20)
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > MAX_BYTES:
                                raise ArtifactError("file grew past the size limit while publishing")
                            h.update(chunk)
                            fout.write(chunk)
                        fout.flush()
                        os.fsync(fout.fileno())
                    digest = h.hexdigest()
                    dup = self.db.one("SELECT * FROM op_artifacts WHERE mission_id=? AND task_id=? AND agent=? AND name=? AND sha256=? "
                                      "AND status='published'", (mid, str(task_id), agent, name, digest))
                    if dup:                                       # the same deliverable again (e.g. a retried step): one artifact
                        tmp.unlink(missing_ok=True)
                        folder.rmdir()
                        return dict(dup, duplicate=True)
                    dest = folder / name
                    os.replace(tmp, dest)                         # atomic on the same volume
                    os.chmod(dest, stat.S_IREAD)                  # read-only: published bytes are never edited in place
                except BaseException:
                    tmp.unlink(missing_ok=True) if tmp.exists() else None
                    try:
                        folder.rmdir()
                    except OSError:
                        pass
                    raise
            finally:
                os.close(fd)
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            prov = dict(provenance or {})
            prov.setdefault("published_by", agent)
            prov.setdefault("source_task", str(task_id))
            version = (int(old["version"]) + 1) if old else 1
            self.db.run("INSERT INTO op_artifacts(id,mission_id,task_id,agent,owner,name,src_path,dest_path,sha256,content_type,size,created,"
                        "description,provenance,supersedes,version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (aid, mid, str(task_id), agent, agent, name, str(src), str(dest.relative_to(root)), digest, ctype, size, self.now(),
                         str(description or "")[:500], json.dumps(prov, default=str)[:2000], supersedes or "", version))
            if old:
                self.db.run("UPDATE op_artifacts SET status='superseded' WHERE id=? AND status='published'", (old["id"],))
                try:
                    oprov = json.loads(old.get("provenance") or "{}")
                except ValueError:
                    oprov = {}
                oprov["superseded_by"] = aid
                self.db.run("UPDATE op_artifacts SET provenance=? WHERE id=?", (json.dumps(oprov, default=str)[:2000], old["id"]))
        self._log(mid, "artifact_published", artifact=aid, agent=agent, task=str(task_id), name=name, sha256=digest[:16], size=size,
                  supersedes=supersedes or "")
        return self.get(aid)

    # ------------------------------------------------------------------ discover / consume
    def get(self, aid: str) -> dict | None:
        r = self.db.one("SELECT * FROM op_artifacts WHERE id=?", (str(aid),))
        return dict(r) if r else None

    def list(self, mission_id: int, include_old: bool = False) -> list[dict]:
        q = "SELECT * FROM op_artifacts WHERE mission_id=?" + ("" if include_old else " AND status='published'") + " ORDER BY created"
        return [dict(r) for r in self.db.query(q, (int(mission_id),))]

    def _file(self, a: dict, workspace: str) -> Path:
        # Do not trust the persisted destination path as a path expression. Reconstruct
        # the only valid layout from the artifact identity and sanitized display name,
        # then reject reparse points at every boundary (including shared/artifacts).
        raw_root = Path(workspace)
        if _is_reparse(raw_root):
            raise ArtifactError("the mission workspace is a link or junction")
        root = raw_root.resolve()
        aid = str(a.get("id") or "")
        name = safe_name(a.get("name") or "")
        if not re.fullmatch(r"[0-9a-f]{16}", aid) or not name:
            raise ArtifactError("the artifact identity is invalid")
        expected_rel = Path("shared") / "artifacts" / aid / name
        try:
            stored_rel = Path(str(a.get("dest_path") or ""))
        except (TypeError, ValueError):
            raise ArtifactError("the artifact destination is invalid") from None
        if stored_rel != expected_rel or stored_rel.is_absolute() or ".." in stored_rel.parts:
            raise ArtifactError("the artifact destination is not its assigned location")
        p = root / expected_rel
        current = root
        for part in expected_rel.parts:
            current = current / part
            if _is_reparse(current):
                raise ArtifactError("the artifact path contains a link or junction")
        if not p.is_file() or not p.resolve().is_relative_to(root / "shared" / "artifacts" / aid):
            raise ArtifactError("the artifact file is not where it should be")
        return p

    def check(self, aid: str, workspace: str) -> tuple[bool, str]:
        """(intact, evidence): re-hash the published file and compare with the recorded hash."""
        a = self.get(aid)
        if not a:
            return False, "no such artifact"
        try:
            p = self._file(a, workspace)
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
        except (OSError, ArtifactError) as e:
            return False, f"can't read the published file: {e}"
        if h.hexdigest() != a["sha256"]:
            return False, f"hash changed since publication ({a['sha256'][:12]}... -> {h.hexdigest()[:12]}...)"
        return True, f"sha256 {a['sha256'][:16]}... matches"

    def consume(self, aid: str, mission_id: int, task_id: str, agent: str, workspace: str, max_chars: int = READ_CHARS) -> dict:
        """Read a published artifact as another agent of the SAME mission. Refused if it changed since it was published."""
        a = self.get(aid)
        if not a or a["mission_id"] != int(mission_id):
            raise ArtifactError(f"artifact {aid} isn't in this mission")
        if a["status"] == "tampered":
            raise ArtifactError(f"artifact {aid} was changed after publication and can't be used")
        p = self._file(a, workspace)
        with open(p, "rb") as f:
            data = f.read(MAX_BYTES + 1)
        digest = hashlib.sha256(data).hexdigest()
        ok = digest == a["sha256"]
        self.db.run("INSERT INTO op_artifact_uses(artifact_id,mission_id,task_id,agent,sha256,ok,ts) VALUES(?,?,?,?,?,?,?)",
                    (aid, int(mission_id), str(task_id), agent, digest, 1 if ok else 0, self.now()))
        if not ok:
            self.db.run("UPDATE op_artifacts SET status='tampered', evidence=? WHERE id=?",
                        (f"hash mismatch when {agent} read it: {digest[:16]}", aid))
            self._log(int(mission_id), "artifact_tampered", artifact=aid, agent=agent)
            raise ArtifactError(f"artifact {aid} no longer matches its published hash - it was changed; it was not used")
        self._log(int(mission_id), "artifact_consumed", artifact=aid, agent=agent, task=str(task_id))
        text = data[:max_chars * 4].decode("utf-8", errors="replace")[:max_chars]
        binary = "\x00" in text[:2000]
        return dict(a, text="" if binary else text, binary=binary, truncated=len(data) > len(text.encode("utf-8", "replace")))

    def fetch(self, aid: str, mission_id: int, task_id: str, agent: str, workspace: str) -> str:
        """Copy a verified artifact into the consuming agent's private folder (for tools that need a path)."""
        a = self.consume(aid, mission_id, task_id, agent, workspace, max_chars=1)
        _root, private, _shared = self._roots(workspace, agent)
        dest = private / "inbox" / aid / safe_name(a["name"])
        cur = private
        for part in ("inbox", aid):                              # the agent's own folder: still no links/junctions on the way
            cur = cur / part
            if _is_reparse(cur):
                raise ArtifactError("the inbox folder is a link or junction")
            cur.mkdir(exist_ok=True)
        if _is_reparse(dest):
            raise ArtifactError("the inbox file is a link or junction")
        src = self._file(a, workspace)
        tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            with open(src, "rb") as fin:
                data = fin.read(MAX_BYTES + 1)
            if hashlib.sha256(data).hexdigest() != a["sha256"]:   # the bytes written are exactly the bytes that were verified
                raise ArtifactError("artifact changed while it was being copied")
            with open(tmp, "xb") as fout:
                fout.write(data)
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink()
        return str(dest)

    def uses(self, mission_id: int) -> list[dict]:
        return [dict(r) for r in self.db.query("SELECT * FROM op_artifact_uses WHERE mission_id=? ORDER BY ts", (int(mission_id),))]

    def set_verification(self, aid: str, state: str, evidence: str) -> None:
        if state not in ("passed", "failed", "unverified"):
            raise ArtifactError("verification state must be passed, failed or unverified")
        self.db.run("UPDATE op_artifacts SET verification=?, evidence=? WHERE id=? AND status!='tampered'", (state, str(evidence)[:600], aid))

    # ------------------------------------------------------------------ reviews (routed by the Mission Director)
    def request_review(self, mission_id: int, aid: str, requested_by: str, reviewer: str, question: str) -> dict:
        from .agent_team import ROLE_BY_ID
        a = self.get(aid)
        if not a or a["mission_id"] != int(mission_id):
            raise ArtifactError(f"artifact {aid} isn't in this mission")
        if reviewer not in ROLE_BY_ID or reviewer == "mission_director":
            raise ArtifactError(f"'{reviewer}' can't review artifacts")
        if reviewer == requested_by or reviewer == a["agent"]:
            raise ArtifactError("an agent can't review its own work")
        if a["status"] != "published":
            raise ArtifactError(f"artifact {aid} is {a['status']}; review its latest version")
        n = self.db.one("SELECT COUNT(*) AS n FROM op_reviews WHERE artifact_id=?", (aid,))["n"]
        if n >= MAX_REVIEWS_PER_ARTIFACT:
            raise ArtifactError(f"artifact {aid} already had {n} reviews (limit {MAX_REVIEWS_PER_ARTIFACT})")
        rid = self.db.run("INSERT INTO op_reviews(mission_id,artifact_id,requested_by,reviewer,question,created,updated) VALUES(?,?,?,?,?,?,?)",
                          (int(mission_id), aid, requested_by, reviewer, str(question or "")[:600], self.now(), self.now()))
        self._log(int(mission_id), "review_requested", review=rid, artifact=aid, by=requested_by, reviewer=reviewer)
        return self.review(rid)

    def review(self, rid: int) -> dict | None:
        r = self.db.one("SELECT * FROM op_reviews WHERE id=?", (int(rid),))
        return dict(r) if r else None

    def reviews(self, mission_id: int, status: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM op_reviews WHERE mission_id=?", [int(mission_id)]
        if status:
            q += " AND status=?"
            args.append(status)
        return [dict(r) for r in self.db.query(q + " ORDER BY id", tuple(args))]

    def assign_review(self, rid: int, task_id: str) -> None:
        self.db.run("UPDATE op_reviews SET task_id=?, status='routed', updated=? WHERE id=? AND status='requested'", (str(task_id), self.now(), int(rid)))

    def respond(self, rid: int, reviewer: str, verdict: str, note: str, correction: str = "", *, mission_id: int | None = None,
                task_id: str | None = None) -> dict:
        """Record the assigned reviewer's verdict. From an agent (tools pass mission_id/task_id) it must come from the exact review
        task the Mission Director routed, in the same mission, and the reviewer must have READ the artifact in that task - a
        verdict without reading it is refused. The author can never be the reviewer (request_review)."""
        r = self.review(rid)
        if not r:
            raise ArtifactError(f"no review #{rid}")
        if mission_id is not None and r["mission_id"] != int(mission_id):
            raise ArtifactError(f"review #{rid} isn't in this mission")
        if r["reviewer"] != reviewer:
            raise ArtifactError(f"review #{rid} is assigned to {r['reviewer']}")
        if r["status"] not in ("requested", "routed"):
            raise ArtifactError(f"review #{rid} is already {r['status']}")
        if task_id is not None and (r["status"] != "routed" or r["task_id"] != str(task_id)):
            raise ArtifactError(f"review #{rid} must be answered in the review task the Mission Director scheduled (step {r['task_id'] or '?'})")
        if verdict not in VERDICTS:
            raise ArtifactError("verdict must be approved or changes_requested")
        if task_id is not None and not self.read_by(r["artifact_id"], reviewer, str(task_id)):
            raise ArtifactError("read the artifact with artifact.read first - a verdict needs the content you actually checked")
        if correction:
            c = self.get(correction)
            if not c or c["supersedes"] != r["artifact_id"]:
                raise ArtifactError("a correction must be published as a new version of the reviewed artifact (supersedes=...)")
        # A reviewer task can race with a duplicate tool call (or a resumed worker).
        # Make the verdict a compare-and-set: only the exact still-open review row we
        # validated above may transition. Without this, two concurrent answers could
        # both appear successful and the last writer would silently replace the verdict.
        changed = self.db.changed(
            "UPDATE op_reviews SET status=?, verdict_note=?, correction=?, updated=? "
            "WHERE id=? AND reviewer=? AND status=? AND task_id=?",
            (verdict, str(note or "")[:1500], correction or "", self.now(), int(rid),
             reviewer, r["status"], str(r["task_id"] or "")),
        )
        if changed != 1:
            raise ArtifactError(f"review #{rid} was answered or changed by another operation; reload it before responding")
        a = self.get(r["artifact_id"]) or {}
        self.set_verification(r["artifact_id"], "passed" if verdict == "approved" else "failed",
                              f"review #{rid} by {reviewer} (read sha256 {str(a.get('sha256', ''))[:16]}): {verdict}: {str(note or '')[:300]}")
        self._log(r["mission_id"], "review_answered", review=int(rid), verdict=verdict, reviewer=reviewer, correction=correction or "")
        return self.review(rid)

    def cleanup(self, mission_id: int, workspace: str) -> int:   # call only when no publication of this mission is in flight
        """After a crash: remove half-written '.incoming-*' files and artifact folders that were never recorded (a publication
        either finished - row written after the atomic rename - or it never happened). Recorded artifacts are never touched."""
        shared = Path(workspace) / "shared" / "artifacts"
        if not shared.is_dir() or _is_reparse(shared):
            return 0
        known = {r["id"] for r in self.db.query("SELECT id FROM op_artifacts WHERE mission_id=?", (int(mission_id),))}
        n = 0
        for d in shared.iterdir():
            if _is_reparse(d) or not d.is_dir():
                continue
            unrecorded = d.name not in known
            for f in d.iterdir():
                if (f.name.startswith(".incoming-") or unrecorded) and f.is_file() and not _is_reparse(f):
                    os.chmod(f, stat.S_IREAD | stat.S_IWRITE)
                    f.unlink()
                    n += 1
            if unrecorded and not any(d.iterdir()):
                d.rmdir()
        if n:
            self._log(int(mission_id), "artifact_cleanup", removed=n)
        return n
