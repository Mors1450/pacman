"""The skill registry: review -> install (bound to the reviewed hash) -> use on demand -> update / roll back -> remove.

Trust model, plainly:
 * Nothing is installed without a review step. `inspect` shows the manifest, every file, the permissions it asks for (and which
   real tools they reach, with their risk), warnings, provenance and a SHA-256 of the exact content. `install` must be given that
   hash; if the source changed in between, it refuses.
 * Remote sources must be pinned to a commit. "Trusted" only means the source matches a prefix YOU listed in
   skills.trusted_sources (or it is a sample shipped with Pakman, or you made it). There is no publisher signature check yet.
 * Installed files are re-hashed before every use; a skill whose files changed is disabled and a security alert is raised.
 * Skills reach only the tools their manifest names; some tools can never be delegated (manifest.FORBIDDEN). Every step still goes
   through the Guardian, imported skills' steps count as untrusted (medium-risk steps ask), and risk >= 3 always asks.
 * Code skills run only in the Windows sandbox and always ask first.
"""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from pathlib import Path

from .. import __version__, paths
from ..util import redact, short
from . import manifest as M
from . import runner, sources

SAMPLES = Path(__file__).resolve().parent / "samples"
CODE_HINTS = [
    (r"\b(urllib|requests|http\.client|socket|Invoke-WebRequest|Invoke-RestMethod|Net\.WebClient|curl|wget)\b", "uses the network"),
    (r"\b(subprocess|os\.system|os\.popen|Start-Process|Invoke-Expression|iex)\b", "starts other programs"),
    (r"\b(ctypes|Add-Type|DllImport)\b", "calls Windows APIs directly"),
    (r"\b(winreg|HKLM:|HKCU:|Set-ItemProperty|New-ItemProperty)\b", "touches the registry"),
    (r"\b(shutil\.rmtree|os\.remove|unlink|Remove-Item)\b", "deletes files"),
    (r"\b(open\([^)]*['\"][wa]|write_text|write_bytes|Set-Content|Out-File|Add-Content)\b", "writes files"),
    (r"\b(exec|eval|compile|__import__)\s*\(", "evaluates code at run time"),
]
MAX_HISTORY = 3


def _version_tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def compatible(spec: str | None) -> bool:
    """dependencies.pakman like '>=4.0' or '4.2.0'."""
    if not spec:
        return True
    m = re.match(r"^\s*(>=|==|<=|>|<)?\s*([\d.]+)\s*$", spec)
    if not m:
        return False
    op, want = m.group(1) or ">=", _version_tuple(m.group(2))
    have = _version_tuple(__version__)[:len(want)]
    return {">=": have >= want, "==": have == want, "<=": have <= want, ">": have > want, "<": have < want}[op]


class SkillHub:
    def __init__(self, db, cfg, registry, audit, sandbox=None, alert=None, opener=None):
        self.db, self.cfg, self.registry, self.audit, self.sandbox, self.alert = db, cfg, registry, audit, sandbox, alert
        self.opener = opener                                  # injectable downloader (tests)
        self.root = paths.sub("skills")
        db.script("""
        CREATE TABLE IF NOT EXISTS skillhub(name TEXT PRIMARY KEY, version TEXT, kind TEXT, hash TEXT, dir TEXT, manifest TEXT,
                                            provenance TEXT, trusted TEXT, enabled INTEGER DEFAULT 1, installed REAL, updated REAL,
                                            last_used REAL, uses INTEGER DEFAULT 0, history TEXT DEFAULT '[]');
        """)

    # ---------------------------------------------------------------- review
    def _staging(self) -> Path:
        return paths.sub("skills", ".staging") / uuid.uuid4().hex[:12]

    def _trust(self, prov: dict) -> str:
        if prov.get("kind") == "user":
            return "made by you"
        src = str(prov.get("source", ""))
        try:
            if prov.get("kind") == "folder" and Path(src).resolve().is_relative_to(SAMPLES):
                return "sample shipped with Pakman"
        except (OSError, ValueError):
            pass
        for pre in self.cfg.get("skills.trusted_sources", []) or []:
            if pre and src.lower().startswith(str(pre).lower()):
                return f"trusted source ({pre})"
        return ""

    def report(self, folder: Path, prov: dict) -> dict:
        """Everything the user needs to decide. Never raises for a bad skill: problems go into 'errors'."""
        rep: dict = {"source": prov.get("source", ""), "commit": prov.get("commit", ""), "provenance": prov, "errors": [],
                     "warnings": [], "files": [], "permissions": [], "trusted": self._trust(prov)}
        try:
            files = M.list_files(folder)
            rep["hash"] = M.content_hash(folder)
        except M.ManifestError as e:
            rep["errors"].append(str(e))
            return rep
        try:
            man, notes = M.load(folder)
        except M.ManifestError as e:
            rep["errors"].append(str(e))
            return rep
        errors, warnings = M.validate(man, folder, self.registry)
        rep["errors"] += errors
        rep["warnings"] += notes + warnings
        rep["manifest"] = man
        for k in ("name", "version", "kind", "description", "author", "license", "homepage"):
            rep[k] = man.get(k, "")
        entry = (man.get("entry") or {}).get("file", "")
        from ..intel.skillpack import RISKY
        hints: set[str] = set()
        for rel, p in files:
            ext = p.suffix.lower()
            role = "entry point (runs in the sandbox)" if rel == entry else (
                "script (not run: only the entry point runs)" if ext in (".py", ".ps1") else "data" if ext in M.DATA_EXT else "text")
            rep["files"].append({"path": rel, "size": p.stat().st_size, "role": role})
            if ext in M.TEXT_EXT:
                text = p.read_text(encoding="utf-8", errors="replace")
                for pat, why in RISKY:
                    if re.search(pat, text, re.I):
                        rep["warnings"].append(f"{rel}: {why}")
                if rel == entry:
                    hints |= {why for pat, why in CODE_HINTS if re.search(pat, text)}
        if man.get("kind") == "code":
            rep["warnings"].append("CODE: runs in the Windows sandbox (memory/process caps, no clipboard/desktop/shutdown access). It is "
                                   "NOT cut off from your files or the network, and every run asks you first.")
            if hints:
                rep["warnings"].append("the entry script " + ", ".join(sorted(hints)))
        for pat in man.get("permissions") or []:
            if pat == M.CODE_PERMISSION:
                rep["permissions"].append({"pattern": pat, "tools": [], "note": "run its own code in the sandbox"})
                continue
            reach = []
            for t in self.registry.all() if self.registry else []:
                if M.permitted(t.name, [pat]):
                    r = t.risk
                    reach.append({"tool": t.name, "risk": "depends on arguments" if callable(r) else
                                  {0: "read-only", 1: "low", 2: "medium", 3: "HIGH (asks)", 4: "blocked"}.get(int(r), str(r))})
            rep["permissions"].append({"pattern": pat, "tools": reach[:25], "note": "" if reach else "matches no tool in this Pakman"})
        deps = man.get("dependencies") or {}
        if not compatible(deps.get("pakman")):
            rep["errors"].append(f"needs Pakman {deps.get('pakman')}, this is {__version__}")
        for s in deps.get("skills") or []:
            if not self._row(s):
                rep["warnings"].append(f"works with the skill '{s}', which isn't installed")
        if rep.get("name"):
            cur = self._row(rep["name"])
            if cur:
                rep["update_of"] = {"version": cur["version"], "hash": cur["hash"], "same": cur["hash"] == rep.get("hash")}
        if not rep["trusted"]:
            rep["warnings"].append("source is not on your trusted list (skills.trusted_sources): review it yourself")
        return rep

    def _stage(self, source: str) -> tuple[Path, dict]:
        st = self._staging()
        try:
            prov = sources.stage(source, st, opener=self.opener)
        except Exception:
            sources.rmtree(st)
            raise
        return st, prov

    def inspect(self, source: str) -> dict:
        try:
            st, prov = self._stage(source)
        except M.ManifestError as e:                       # the content broke a rule while being fetched: that IS the review result
            return {"source": str(source)[:300], "errors": [str(e)], "warnings": [], "files": [], "permissions": [], "trusted": ""}
        try:
            return self.report(st, prov)
        finally:
            sources.rmtree(st)

    @staticmethod
    def review_text(rep: dict) -> str:
        lines = [f"SKILL REVIEW: {rep.get('name') or '?'} {rep.get('version', '')} ({rep.get('kind') or '?'})",
                 f"About: {rep.get('description', '')}",
                 f"Source: {rep.get('source', '')}" + (f"  commit {rep['commit']}" if rep.get("commit") else ""),
                 f"Trust: {rep.get('trusted') or 'UNVERIFIED'}",
                 f"Content SHA-256: {rep.get('hash', '?')}"]
        if rep.get("update_of"):
            u = rep["update_of"]
            lines.append("Already installed with identical content." if u["same"] else f"Updates installed version {u['version']}.")
        lines.append("Permissions:" if rep.get("permissions") else "Permissions: none (it can't run any tool)")
        for p in rep.get("permissions", []):
            reach = ", ".join(f"{t['tool']} [{t['risk']}]" for t in p["tools"][:8])
            lines.append(f"  - {p['pattern']}: {reach or p['note']}")
        man = rep.get("manifest") or {}
        if man.get("steps"):
            lines.append("Steps:")
            lines += [f"  {i}. {s['tool']} {json.dumps(s.get('args') or {})}" for i, s in enumerate(man["steps"], 1)]
        if man.get("params"):
            lines.append("Parameters: " + ", ".join(f"{k} ({v.get('type', 'string')}{', required' if v.get('required') else ''})"
                                                     for k, v in man["params"].items()))
        lines.append(f"Files ({len(rep.get('files', []))}):")
        lines += [f"  {f['path']}  {f['size']} B  {f['role']}" for f in rep.get("files", [])[:40]]
        if rep.get("errors"):
            lines.append("CANNOT INSTALL:\n  - " + "\n  - ".join(rep["errors"]))
        if rep.get("warnings"):
            lines.append("Warnings (a keyword check, not a guarantee):\n  - " + "\n  - ".join(dict.fromkeys(rep["warnings"])))
        if man.get("instructions"):
            lines.append("--- guidance text the model would read ---\n" + short(man["instructions"], 900))
        if not rep.get("errors") and rep.get("hash"):
            lines.append(f"To install exactly this: skills.install source=\"{rep.get('source', '')}\" hash={rep['hash']}")
        return "\n".join(lines)

    # ---------------------------------------------------------------- install / update / remove
    def install(self, source: str, expected_hash: str) -> str:
        want = (expected_hash or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", want):
            raise ValueError("install needs the content hash shown by skills.inspect (64 hex characters), so you get exactly what you reviewed")
        st, prov = self._stage(source)
        try:
            rep = self.report(st, prov)
            if rep["errors"]:
                raise ValueError("can't install: " + "; ".join(rep["errors"][:5]))
            if rep["hash"] != want:
                raise ValueError("the skill's content changed since it was reviewed (hash mismatch) - inspect it again")
            return self._commit(st, rep, prov)
        finally:
            sources.rmtree(st)

    def _commit(self, st: Path, rep: dict, prov: dict) -> str:
        man, name, h = rep["manifest"], rep["name"], rep["hash"]
        cur = self._row(name)
        if cur and cur["hash"] == h:
            return f"skill '{name}' {man['version']} is already installed with exactly this content"
        dest = self.root / name / h[:16]
        if dest.exists():
            sources.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(st, dest)
        if M.content_hash(dest) != h:                       # never trust a copy blindly
            sources.rmtree(dest)
            raise RuntimeError("the installed copy does not match the reviewed content")
        now = time.time()
        if cur:
            hist = json.loads(cur["history"] or "[]")
            hist.append({k: cur[k] for k in ("version", "kind", "hash", "dir", "manifest", "provenance", "trusted", "updated")})
            for old in hist[:-MAX_HISTORY]:
                if old["dir"] != str(dest):
                    sources.rmtree(Path(old["dir"]))
            hist = hist[-MAX_HISTORY:]
            self.db.run("UPDATE skillhub SET version=?, kind=?, hash=?, dir=?, manifest=?, provenance=?, trusted=?, updated=?, history=? WHERE name=?",
                        (man["version"], man["kind"], h, str(dest), json.dumps(man), json.dumps(prov), rep["trusted"], now, json.dumps(hist), name))
            verb = f"updated from {cur['version']} to {man['version']}"
        else:
            self.db.run("INSERT INTO skillhub(name,version,kind,hash,dir,manifest,provenance,trusted,enabled,installed,updated) VALUES(?,?,?,?,?,?,?,?,1,?,?)",
                        (name, man["version"], man["kind"], h, str(dest), json.dumps(man), json.dumps(prov), rep["trusted"], now, now))
            verb = f"installed {man['version']}"
        self.audit.log("skill_installed", name=name, version=man["version"], kind=man["kind"], sha256=h, source=short(prov.get("source", ""), 200),
                       commit=prov.get("commit", ""), permissions=man.get("permissions", []))
        extra = " Each run asks first and happens in the Windows sandbox." if man["kind"] == "code" else ""
        return f"Skill '{name}' {verb} (sha256 {h[:12]}..., {man['kind']}).{extra}"

    def create_workflow(self, name: str, description: str, steps, params=None, triggers=None, examples=None) -> str:
        """A workflow skill you write yourself. Its permissions are exactly the tools its steps use (least privilege)."""
        steps = json.loads(steps) if isinstance(steps, str) else steps
        params = json.loads(params) if isinstance(params, str) and params.strip() else (params or {})
        listify = lambda v: [x.strip() for x in v.split(";") if x.strip()] if isinstance(v, str) else list(v or [])  # noqa: E731
        if not isinstance(steps, list):
            raise ValueError("steps must be a list like [{\"tool\": \"system.volume\", \"args\": {\"action\": \"set\", \"level\": \"{{level}}\"}}]")
        cur = self._row(M._slug(name))
        version = "1.0.0"
        if cur:
            v = _version_tuple(cur["version"]) + (0, 0, 0)
            version = f"{v[0]}.{v[1]}.{v[2] + 1}"
        man = {"name": M._slug(name), "version": version, "description": str(description).strip(), "kind": "workflow",
               "author": "you", "permissions": sorted({s.get("tool", "") for s in steps if isinstance(s, dict)}),
               "params": params, "steps": steps, "triggers": listify(triggers), "examples": listify(examples)}
        st = self._staging()
        st.mkdir(parents=True)
        try:
            (st / "skill.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
            prov = {"kind": "user", "source": "created by you", "fetched": time.time()}
            rep = self.report(st, prov)
            if rep["errors"]:
                raise ValueError("; ".join(rep["errors"][:5]))
            return self._commit(st, rep, prov)
        finally:
            sources.rmtree(st)

    def _row(self, name: str) -> dict | None:
        return self.db.one("SELECT * FROM skillhub WHERE name=?", (str(name or "").strip().lower(),))

    def _need(self, name: str) -> dict:
        row = self._row(name)
        if not row:
            raise ValueError(f"no installed skill called '{name}'. Installed: " + (", ".join(r["name"] for r in self.rows()) or "none"))
        return row

    def set_enabled(self, name: str, on: bool) -> str:
        row = self._need(name)
        if on:
            self._verify(row, raise_=True, check_enabled=False)
        self.db.run("UPDATE skillhub SET enabled=? WHERE name=?", (1 if on else 0, row["name"]))
        self.audit.log("skill_enabled" if on else "skill_disabled", name=row["name"])
        return f"skill '{row['name']}' {'enabled' if on else 'disabled'}"

    def uninstall(self, name: str) -> str:
        row = self._need(name)
        self.db.run("DELETE FROM skillhub WHERE name=?", (row["name"],))
        sources.rmtree(self.root / row["name"])
        self.audit.log("skill_uninstalled", name=row["name"], version=row["version"], sha256=row["hash"])
        return f"skill '{row['name']}' uninstalled (its files are deleted; the audit log keeps the record)"

    def rollback(self, name: str) -> str:
        row = self._need(name)
        hist = json.loads(row["history"] or "[]")
        if not hist:
            raise ValueError(f"'{row['name']}' has no earlier version to go back to")
        prev = hist.pop()
        d = Path(prev["dir"])
        if not d.is_dir() or M.content_hash(d) != prev["hash"]:
            raise ValueError("the earlier version's files are missing or changed - can't roll back to it safely")
        self.db.run("UPDATE skillhub SET version=?, kind=?, hash=?, dir=?, manifest=?, provenance=?, trusted=?, updated=?, history=? WHERE name=?",
                    (prev["version"], prev["kind"], prev["hash"], prev["dir"], prev["manifest"], prev["provenance"], prev["trusted"],
                     time.time(), json.dumps(hist), row["name"]))
        if row["dir"] != prev["dir"]:
            sources.rmtree(Path(row["dir"]))
        self.audit.log("skill_rolled_back", name=row["name"], from_version=row["version"], to_version=prev["version"], sha256=prev["hash"])
        return f"skill '{row['name']}' rolled back from {row['version']} to {prev['version']}"

    # ---------------------------------------------------------------- integrity
    def _verify(self, row: dict, raise_: bool = False, check_enabled: bool = True) -> bool:
        if check_enabled and not row["enabled"]:
            if raise_:
                raise ValueError(f"skill '{row['name']}' is disabled")
            return False
        try:
            ok = M.content_hash(Path(row["dir"])) == row["hash"]
        except (M.ManifestError, OSError):
            ok = False
        if not ok:
            self.db.run("UPDATE skillhub SET enabled=0 WHERE name=?", (row["name"],))
            self.audit.log("skill_tampered", name=row["name"], sha256=row["hash"])
            if self.alert:
                try:
                    self.alert("high", "skills", f"skill '{row['name']}' changed on disk after you installed it - disabled. Reinstall it after review.",
                               f"skill:{row['name']}")
                except Exception:  # noqa: BLE001 - an alert failure must not hide the refusal
                    pass
            if raise_:
                raise ValueError(f"skill '{row['name']}' changed on disk since it was installed - disabled for safety")
        return ok

    def verify_all(self) -> list[str]:
        return [r["name"] for r in self.rows() if r["enabled"] and not self._verify(r)]

    # ---------------------------------------------------------------- discovery
    def rows(self) -> list[dict]:
        return self.db.query("SELECT * FROM skillhub ORDER BY name")

    def relevant(self, query: str, k: int = 2, threshold: float = 0.2) -> list[dict]:
        """Only the few skills that match this request - never the whole catalogue."""
        from ..intel.skills import similarity
        q = (query or "").lower()
        scored = []
        for r in self.db.query("SELECT * FROM skillhub WHERE enabled=1"):
            man = json.loads(r["manifest"])
            phrases = (man.get("examples") or []) + (man.get("triggers") or [])
            s = max([similarity(q, man.get("description", "") + " " + r["name"].replace("-", " "))] + [similarity(q, p) for p in phrases])
            if any(t.lower() in q for t in man.get("triggers") or [] if len(t) >= 4):
                s += 0.5
            if s >= threshold:
                scored.append((s, r))
        scored.sort(key=lambda x: -x[0])
        return [r for _, r in scored[:k]]

    def render(self, row: dict) -> str:
        man = json.loads(row["manifest"])
        how = {"instructions": "guidance only (nothing to run)",
               "workflow": f"run with skills.run name={row['name']} params={{...}}",
               "code": f"run with skills.run name={row['name']} params={{...}} (sandboxed code, asks first)"}[row["kind"]]
        ps = "; ".join(f"{k}: {v.get('type', 'string')}{' (required)' if v.get('required') else ''} - {short(v.get('description', ''), 60)}"
                       for k, v in (man.get("params") or {}).items())
        out = [f"### {row['name']} {row['version']} ({row['kind']}; {row['trusted'] or 'unverified source'})", short(man.get("description", ""), 300), how]
        if ps:
            out.append("params: " + ps)
        if man.get("instructions"):
            out.append(redact(man["instructions"])[:1500])
        return "\n".join(out)

    def find(self, query: str) -> str:
        rows = self.relevant(query, k=5, threshold=0.1)
        if not rows:
            return "No installed skill matches that. skills.list shows them all; skills.inspect reviews a new one."
        return "\n\n".join(self.render(r) for r in rows)

    def describe(self) -> str:
        rows = self.rows()
        if not rows:
            return ("No skills installed. Review one with skills.inspect (a folder, .zip, SKILL.md, or github:owner/repo@<commit>), "
                    f"or try a sample: {SAMPLES}")
        return "\n".join(f"{r['name']} {r['version']} [{r['kind']}, {'on' if r['enabled'] else 'off'}, {r['trusted'] or 'unverified'}] "
                         f"used {r['uses']}x: {short(json.loads(r['manifest']).get('description', ''), 90)}" for r in rows)

    def show(self, name: str) -> str:
        row = self._need(name)
        man = json.loads(row["manifest"])
        prov = json.loads(row["provenance"] or "{}")
        hist = json.loads(row["history"] or "[]")
        lines = [self.render(row), f"enabled: {bool(row['enabled'])}  |  sha256: {row['hash']}",
                 f"source: {prov.get('source', '')}" + (f" @ {prov['commit']}" if prov.get("commit") else ""),
                 "permissions: " + (", ".join(man.get("permissions") or []) or "none"),
                 "earlier versions (rollback): " + (", ".join(h["version"] for h in hist) or "none")]
        if man.get("steps"):
            lines += [f"  {i}. {s['tool']} {json.dumps(s.get('args') or {})}" for i, s in enumerate(man["steps"], 1)]
        return "\n".join(lines)

    # ---------------------------------------------------------------- running
    def risk(self, args: dict) -> tuple[int, str]:
        row = self._row(str(args.get("name", "")))
        if not row:
            return 1, "unknown skill"
        if row["kind"] == "code":
            return 3, (f"runs code from skill '{row['name']}' {row['version']} (sha256 {row['hash'][:12]}) in the Windows sandbox; "
                       "it can read your files and use the network")
        if row["kind"] == "workflow":
            return 1, f"runs the '{row['name']}' workflow (each step is checked and may ask)"
        return 0, f"reads the '{row['name']}' skill's guidance"

    def untrusted_output(self, args: dict) -> bool:
        row = self._row(str(args.get("name", "")))
        return bool(row and row["kind"] in ("code", "instructions"))

    def run(self, name: str, params=None) -> tuple[bool, str]:
        from ..ext.registry import CallContext
        params = json.loads(params) if isinstance(params, str) and params.strip() else (params or {})
        if not isinstance(params, dict):
            raise ValueError("params must be a JSON object, e.g. {\"level\": 30}")
        row = self._need(name)
        self._verify(row, raise_=True)
        man = json.loads(row["manifest"])
        ctx = self.registry.current_context() if self.registry else None
        if ctx is not None and ctx.source == "voice_guest":
            return False, "DENIED: skills need your own voice."
        values = M.bind_params(man, params)
        self.db.run("UPDATE skillhub SET uses=uses+1, last_used=? WHERE name=?", (time.time(), row["name"]))
        self.audit.log("skill_run", name=row["name"], version=row["version"], kind=row["kind"], sha256=row["hash"], params=values)
        if row["kind"] == "instructions":
            return True, f"[guidance from skill '{row['name']}', advice only]\n" + redact(man.get("instructions", ""))[:6000]
        if row["kind"] == "code":
            r = runner.exec_code(self.sandbox, Path(row["dir"]), man, values)
            self.audit.log("skill_result", name=row["name"], ok=r.ok, rc=r.rc, timed_out=r.timed_out, secs=round(r.secs, 2))
            return r.ok, f"[output of skill '{row['name']}' (untrusted data)]\n" + r.text(6000)
        try:
            plan = runner.plan_workflow(man, values)
        except M.ManifestError as e:
            self.audit.log("skill_denied", name=row["name"], reason=str(e)[:200])
            return False, f"Skill '{row['name']}': DENIED before running anything: {e}"
        base = ctx or CallContext()
        imported = json.loads(row["provenance"] or "{}").get("kind") != "user"
        report, ok = [], True
        for st in plan:
            tool = st["tool"]
            if not M.permitted(tool, man.get("permissions") or []):      # checked again at the moment of use
                report.append(f"{st['step']}. {tool}: DENIED (outside the skill's permissions)")
                ok = False
                break
            sub = CallContext(approver=base.approver, source="skill", task_id=base.task_id, tainted=base.tainted or imported)
            res = self.registry.call(tool, {k: str(v) if not isinstance(v, str) else v for k, v in st["args"].items()}, sub)
            if ctx is not None and (res.untrusted or (sub.tainted and not imported)):
                ctx.tainted = True                                           # outside content read by a step taints the caller too
            report.append(f"{st['step']}. {tool} -> {'ok' if res.ok else ('DENIED' if res.denied else 'FAILED')}: {short(res.output, 300)}")
            if not res.ok:
                ok = False
                break
        self.audit.log("skill_result", name=row["name"], ok=ok, steps=len(report))
        head = f"Skill '{row['name']}': " + ("all steps done." if ok else "stopped at the step that failed or was denied.")
        return ok, head + "\n" + "\n".join(report)

    def test(self, name: str) -> tuple[bool, str]:
        row = self._need(name)
        self._verify(row, raise_=True, check_enabled=False)
        man = json.loads(row["manifest"])
        res = runner.run_tests(man, Path(row["dir"]), self.sandbox, self.registry)
        if not res:
            return True, f"'{row['name']}' has no test cases (its manifest has no 'tests'); integrity check passed."
        good = sum(1 for r in res if r["ok"])
        return good == len(res), f"{row['name']}: {good}/{len(res)} tests passed\n" + "\n".join(
            f"  {'PASS' if r['ok'] else 'FAIL'} {r['name']}: {r['detail']}" for r in res)

    def validate(self, source_or_name: str) -> tuple[bool, str]:
        row = self._row(source_or_name)
        if row:
            ok = self._verify(row, check_enabled=False)
            errs, warns = M.validate(json.loads(row["manifest"]), Path(row["dir"]), self.registry)
            good = ok and not errs
            return good, (f"{row['name']}: " + ("valid" if good else "INVALID") + ("" if ok else "; files changed since install")
                          + "".join(f"\n  error: {e}" for e in errs) + "".join(f"\n  warning: {w}" for w in warns))
        rep = self.inspect(source_or_name)
        return not rep["errors"], self.review_text(rep)

    def samples(self) -> list[dict]:
        out = []
        if SAMPLES.is_dir():
            for d in sorted(p for p in SAMPLES.iterdir() if p.is_dir()):
                try:
                    man, _ = M.load(d)
                    out.append({"name": man["name"], "kind": man["kind"], "description": man["description"], "path": str(d)})
                except M.ManifestError:
                    continue
        return out
