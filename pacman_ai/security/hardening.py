"""Pakman's own security pass. Pakman runs commands and can click your screen, so it checks ITSELF:

  1. Integrity   - a fingerprint (sha256) of every Pakman source file; later you can see what changed.
                   Honest limit: someone who can write your files could rewrite the fingerprint too, so the fingerprint's own
                   hash is also written to the tamper-evident audit log.
  2. Code scan   - reads Pakman's code and plugins for dangerous patterns (shell=True, eval/exec, pickle, disabled TLS,
                   hard-coded keys). Known/accepted findings are remembered so only NEW ones are shouted about.
  3. Dependencies- looks up your installed Python packages in the public OSV vulnerability database (needs internet).
  4. This machine- file permissions on your private data, risky settings you switched on, ports Pakman listens on, apt updates.

Every check is read-only and can never raise: a failing check becomes a finding, not a crash."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import io
import csv
import stat
import subprocess
import time
from pathlib import Path

from .. import paths

SEV_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


def _f(sev: str, area: str, message: str, fix: str = "", **extra) -> dict:
    return {"severity": sev, "area": area, "message": message, "fix": fix, **extra}


# ----------------------------------------------------------------------------- 1. integrity
def _code_files(root: Path):
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".json", ".service") and ".__" not in p.name:
            yield p


class Integrity:
    def __init__(self, roots: list[Path] | None = None, store: Path | None = None, audit=None):
        self.roots = [Path(r) for r in (roots or [paths.PKG_DIR, paths.PROJECT_DIR / "plugins_builtin"]) if Path(r).exists()]
        self.store = Path(store) if store else paths.file("integrity.json")
        self.audit = audit

    def fingerprint(self) -> dict[str, str]:
        out = {}
        for r in self.roots:
            for p in _code_files(r):
                out[f"{r.name}/{p.relative_to(r).as_posix()}"] = hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    def baseline(self) -> dict:
        files = self.fingerprint()
        data = {"created": time.time(), "files": files}
        blob = json.dumps(data, sort_keys=True)
        self.store.write_text(blob, encoding="utf-8")
        os.chmod(self.store, 0o600)
        digest = hashlib.sha256(blob.encode()).hexdigest()
        if self.audit:
            try:
                self.audit.log("integrity_baseline", files=len(files), digest=digest)
            except Exception:  # noqa: BLE001
                pass
        return {"files": len(files), "digest": digest}

    def check(self) -> dict:
        if not self.store.exists():
            return {"status": "no_baseline", "modified": [], "added": [], "removed": []}
        try:
            base = json.loads(self.store.read_text(encoding="utf-8"))["files"]
        except (OSError, ValueError, KeyError):
            return {"status": "damaged", "modified": [], "added": [], "removed": []}
        now = self.fingerprint()
        mod = sorted(k for k in now if k in base and now[k] != base[k])
        add = sorted(k for k in now if k not in base)
        rem = sorted(k for k in base if k not in now)
        return {"status": "changed" if (mod or add or rem) else "ok", "modified": mod, "added": add, "removed": rem}


# ----------------------------------------------------------------------------- 2. code scan
SECRET_RE = re.compile(r"""(?ix)(?:api[_-]?key|secret|passwd|password|token)\s*[:=]\s*['"][A-Za-z0-9_\-/+=]{16,}['"]""")
KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def _call_name(node: ast.Call) -> str:
    f = node.func
    parts = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr)
        f = f.value
    if isinstance(f, ast.Name):
        parts.append(f.id)
    return ".".join(reversed(parts))


def scan_source(src: str, filename: str = "<src>") -> list[dict]:
    """Findings for one file's source text: [{rule, severity, line, message}]."""
    out = []
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return [{"rule": "syntax", "severity": "high", "line": e.lineno or 0, "message": f"does not even parse: {e.msg}", "file": filename}]
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            name = _call_name(n)
            kw = {k.arg: k.value for k in n.keywords if k.arg}
            if name in ("eval", "exec"):
                out.append(("eval-exec", "high", n.lineno, f"{name}() runs arbitrary code"))
            elif name in ("os.system", "os.popen"):
                out.append(("os-system", "medium", n.lineno, f"{name}() runs a shell command"))
            elif name.startswith("subprocess.") and isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True:
                out.append(("shell-true", "medium", n.lineno, "subprocess with shell=True (command injection risk if any part is user-controlled)"))
            elif name in ("pickle.load", "pickle.loads", "marshal.loads", "shelve.open"):
                out.append(("unsafe-deserialize", "high", n.lineno, f"{name}() can execute code from untrusted data"))
            elif name == "yaml.load" and "Loader" not in kw:
                out.append(("yaml-load", "high", n.lineno, "yaml.load without a safe loader"))
            elif name == "tempfile.mktemp":
                out.append(("mktemp", "low", n.lineno, "tempfile.mktemp is race-prone; use mkstemp"))
            elif name in ("__import__", "importlib.import_module") and n.args and not isinstance(n.args[0], ast.Constant):
                out.append(("dynamic-import", "low", n.lineno, "imports a module chosen at run time"))
            if isinstance(kw.get("verify"), ast.Constant) and kw["verify"].value is False:
                out.append(("tls-off", "high", n.lineno, "TLS certificate checking is turned off"))
            if name.endswith("_create_unverified_context") or name == "ssl._create_unverified_context":
                out.append(("tls-off", "high", n.lineno, "unverified TLS context"))
        elif isinstance(n, ast.ExceptHandler) and n.type is None and len(n.body) == 1 and isinstance(n.body[0], ast.Pass):
            out.append(("bare-except", "info", n.lineno, "bare 'except: pass' hides errors"))
    for i, line in enumerate(src.splitlines(), 1):
        if KEY_RE.search(line) or SECRET_RE.search(line):
            out.append(("hardcoded-secret", "high", i, "looks like a hard-coded secret"))
    return [{"rule": r, "severity": s, "line": ln, "message": m, "file": filename} for r, s, ln, m in out]


class CodeScan:
    """Scans Pakman's code and plugins. `accepted` findings (fingerprinted by file+rule+code line) are not reported again."""

    def __init__(self, roots: list[Path] | None = None, store: Path | None = None):
        self.roots = [Path(r) for r in (roots or [paths.PKG_DIR, paths.PROJECT_DIR / "plugins_builtin", paths.home() / "plugins"]) if Path(r).exists()]
        self.store = Path(store) if store else paths.file("security_accepted.json")

    @staticmethod
    def _key(f: dict, line_text: str) -> str:
        return hashlib.sha256(f"{f['file']}|{f['rule']}|{line_text.strip()}".encode()).hexdigest()[:16]

    def _accepted(self) -> set[str]:
        try:
            return set(json.loads(self.store.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return set()

    def scan(self, min_severity: str = "medium") -> tuple[list[dict], int]:
        accepted, found, hidden = self._accepted(), [], 0
        for root in self.roots:
            for p in sorted(root.rglob("*.py")):
                if "__pycache__" in p.parts:
                    continue
                try:
                    src = p.read_text(errors="replace", encoding="utf-8")
                except OSError:
                    continue
                lines = src.splitlines()
                rel = f"{root.name}/{p.relative_to(root).as_posix()}"
                for f in scan_source(src, rel):
                    if SEV_ORDER[f["severity"]] > SEV_ORDER[min_severity]:
                        continue
                    f["key"] = self._key(f, lines[f["line"] - 1] if 0 < f["line"] <= len(lines) else "")
                    if f["key"] in accepted:
                        hidden += 1
                    else:
                        found.append(f)
        return found, hidden

    def accept_all(self, min_severity: str = "medium") -> int:
        found, _ = self.scan(min_severity)
        keys = self._accepted() | {f["key"] for f in found}
        self.store.write_text(json.dumps(sorted(keys)), encoding="utf-8")
        os.chmod(self.store, 0o600)
        return len(found)


# ----------------------------------------------------------------------------- 3. dependencies
OSV_URL = "https://api.osv.dev/v1/querybatch"


def installed_packages() -> dict[str, str]:
    from importlib import metadata
    out = {}
    for d in metadata.distributions():
        try:
            out[d.metadata["Name"]] = d.version
        except Exception:  # noqa: BLE001
            continue
    return out


def check_dependencies(post=None, packages: dict[str, str] | None = None) -> list[dict]:
    """Look installed packages up in OSV. `post(url, payload)->dict` is injectable for tests."""
    pk = packages if packages is not None else installed_packages()
    if not pk:
        return [_f("info", "dependencies", "no Python packages to check")]
    items = sorted(pk.items())[:900]
    payload = {"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in items]}
    try:
        res = (post or _osv_post)(OSV_URL, payload)
    except Exception as e:  # noqa: BLE001
        return [_f("info", "dependencies", f"couldn't reach the vulnerability database ({type(e).__name__}) - connect to the internet and run this again")]
    out = []
    for (name, ver), r in zip(items, res.get("results", [])):
        vulns = r.get("vulns") or []
        if vulns:
            ids = ", ".join(v.get("id", "?") for v in vulns[:3]) + (" ..." if len(vulns) > 3 else "")
            out.append(_f("medium", "dependencies", f"{name} {ver} has known vulnerabilities ({ids})",
                          f"update Pakman to a release with a newer {name} (Settings > Updates)", package=name))
    return out or [_f("info", "dependencies", f"{len(items)} Python packages checked - none have known vulnerabilities")]


def _osv_post(url: str, payload: dict) -> dict:
    import urllib.request
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:    # noqa: S310 - fixed https URL
        return json.loads(r.read())


# ----------------------------------------------------------------------------- 4. this machine
PRIVATE_FILES = ("vault.enc", "config.json", "pacman.db", "hud_token", "phone_pair.json", "integrity.json")


def check_permissions(home: Path | None = None) -> list[dict]:
    home = Path(home) if home else paths.home()
    out = []
    if os.name == "nt":                                   # Unix permission bits don't exist on Windows: your data folder is private to your account by default
        return out
    try:
        m = stat.S_IMODE(home.stat().st_mode)
        if m & 0o077:
            out.append(_f("medium", "files", f"{home} is readable by other users (mode {m:o})", f"chmod 700 {home}"))
    except OSError:
        pass
    for name in PRIVATE_FILES:
        p = home / name
        if p.exists():
            m = stat.S_IMODE(p.stat().st_mode)
            if m & 0o077:
                out.append(_f("high" if name in ("vault.enc", "hud_token") else "medium", "files",
                              f"{name} can be read by other users (mode {m:o})", f"chmod 600 {p}"))
    return out


def check_settings(cfg) -> list[dict]:
    out = []
    risky = [("phone.allow_high", "phone control may run HIGH-risk actions (needs only a Telegram message)"),
             ("hud.allow_actions", "the web HUD can approve actions"),
             ("home.allow_sensitive", "smart-home locks, garage doors and alarms can be operated"),
             ("screen_agent.allow_terminal", "the screen agent may type into terminals")]
    for key, why in risky:
        if cfg.get(key):
            out.append(_f("medium", "settings", f"{key} is ON: {why}", f"turn it off: pacman-ai config set {key} false"))
    if cfg.get("phone.enabled") and not cfg.get("phone.chat_ids"):
        out.append(_f("low", "settings", "phone control is on but no chat is paired yet", "pair it: pacman-ai phone pair"))
    if str(cfg.get("brain.mode", "auto")) != "local" and not cfg.get("brain.cloud_ok", True):
        out.append(_f("info", "settings", "cloud models are allowed"))
    return out


def check_ports(run=None) -> list[dict]:
    """Python/Pakman programs listening on ALL network interfaces (Pakman's own servers must be localhost-only).
    Windows: netstat -ano lists listening TCP sockets with their PID; tasklist names the PIDs."""
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, timeout=10))
    try:
        listen = runner(["netstat", "-ano", "-p", "TCP"]).stdout
        names = runner(["tasklist", "/FO", "CSV", "/NH"]).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pid_name = {}
    for row in csv.reader(io.StringIO(names or "")):
        if len(row) >= 2 and row[1].strip().isdigit():
            pid_name[row[1].strip()] = row[0].strip()
    out = []
    for line in (listen or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
            continue
        local, pid = parts[1], parts[4]
        name = pid_name.get(pid, "")
        if not re.match(r"(?i)^(?:pythonw?|pakman)\.exe$", name):
            continue
        host = local.rsplit(":", 1)[0].strip("[]")
        if host in ("0.0.0.0", "::", "*", ""):
            out.append(_f("high", "network", f"{name} (PID {pid}) is listening on ALL interfaces ({local}) - anyone on your network can reach it",
                          "bind it to 127.0.0.1 only", port=local))
    return out


def check_updates(run=None, now=None) -> list[dict]:
    """Windows Update problems as findings (read-only): disabled service, paused, restart pending, failed or very old updates.
    `run` replaces the PowerShell query (tests pass the parsed result)."""
    import datetime as dt
    try:
        if run is not None:
            d = run()
        else:
            from ..winapp import pchealth, winps
            d = winps.run_json(pchealth.UPDATE_PS, {}, timeout=90) or {}
    except Exception:  # noqa: BLE001 - no answer from Windows Update: no finding (never a guess)
        return []
    if not isinstance(d, dict) or not d:
        return []
    from ..winapp import winps
    hist = winps.as_list(d.get("history"))
    out = []
    if d.get("wu_mode") == "Disabled":
        out.append(_f("high", "updates", "the Windows Update service is disabled - no security updates arrive",
                      "set the Windows Update service back to Manual (needs administrator rights)"))
    if d.get("paused_until"):
        out.append(_f("medium", "updates", f"Windows updates are paused until {str(d['paused_until'])[:10]}", "Settings > Windows Update > Resume updates"))
    if d.get("reboot"):
        out.append(_f("low", "updates", "a restart is waiting to finish installing updates", "restart when it suits you"))
    ok = [h.get("date", "") for h in hist if h.get("result") in (2, 3)] + ([d["last_hotfix"]] if d.get("last_hotfix") else [])
    newest = max((x for x in ok if x), default="")
    if newest:
        try:
            today = dt.date.fromtimestamp(now) if now else dt.date.today()
            age = (today - dt.date.fromisoformat(newest[:10])).days
        except ValueError:
            age = 0
        if age > 45:
            out.append(_f("medium", "updates", f"the last Windows update was installed {age} days ago", "Settings > Windows Update > Check for updates"))
    failed = {str(h.get("title") or "") for h in hist if h.get("result") in (4, 5)}
    later = {str(h.get("title") or "") for h in hist if h.get("result") in (2, 3)}
    if failed - later:
        out.append(_f("medium", "updates", f"{len(failed - later)} Windows update(s) failed to install", "ask Pakman 'check windows updates' for the error and fix"))
    return out


# ----------------------------------------------------------------------------- everything
class SecurityPass:
    def __init__(self, cfg, audit=None, integrity: Integrity | None = None, code: CodeScan | None = None):
        self.cfg, self.audit = cfg, audit
        self.integrity = integrity or Integrity(audit=audit)
        self.code = code or CodeScan()

    def run(self, deps: bool = True, system: bool = True, post=None) -> list[dict]:
        out: list[dict] = []

        def guard(area, fn):
            try:
                out.extend(fn())
            except Exception as e:  # noqa: BLE001 - one broken check must not hide the others
                out.append(_f("info", area, f"this check couldn't run ({type(e).__name__}: {e})"))

        def integ():
            r = self.integrity.check()
            if r["status"] == "no_baseline":
                return [_f("info", "integrity", "no fingerprint of Pakman's files yet", "pacman-ai security --baseline")]
            if r["status"] == "damaged":
                return [_f("high", "integrity", "the integrity record is unreadable", "pacman-ai security --baseline (after checking your install)")]
            if r["status"] == "changed":
                sev = "high" if r["modified"] or r["removed"] else "medium"
                detail = ", ".join((r["modified"] + r["added"] + r["removed"])[:4])
                return [_f(sev, "integrity", f"Pakman's own files changed since the last fingerprint ({len(r['modified'])} modified, "
                                              f"{len(r['added'])} new, {len(r['removed'])} removed: {detail})",
                           "if YOU updated or edited it: pacman-ai security --baseline. If not, restore: pacman-ai update --rollback")]
            return [_f("info", "integrity", "Pakman's files match the fingerprint")]

        def code():
            found, hidden = self.code.scan()
            res = [_f(f["severity"], "code", f"{f['file']}:{f['line']} {f['message']}", "review it; if it's intended: pacman-ai security --accept") for f in found]
            return res or [_f("info", "code", f"no new risky code patterns ({hidden} known/accepted)")]

        guard("integrity", integ)
        guard("code", code)
        if deps:
            guard("dependencies", lambda: check_dependencies(post))
        if system:
            guard("files", check_permissions)
            guard("settings", lambda: check_settings(self.cfg))
            guard("network", check_ports)
            guard("updates", check_updates)
        out.sort(key=lambda f: SEV_ORDER[f["severity"]])
        if self.audit:
            try:
                self.audit.log("security_pass", high=sum(f["severity"] == "high" for f in out), total=len(out))
            except Exception:  # noqa: BLE001
                pass
        return out


def render(findings: list[dict], show_info: bool = True) -> str:
    sym = {"high": "✘", "medium": "!", "low": "·", "info": "✔"}
    lines = []
    for f in findings:
        if f["severity"] == "info" and not show_info:
            continue
        lines.append(f"  {sym[f['severity']]} [{f['area']}] {f['message']}")
        if f["severity"] != "info" and f["fix"]:
            lines.append(f"      fix: {f['fix']}")
    h = sum(f["severity"] == "high" for f in findings)
    m = sum(f["severity"] == "medium" for f in findings)
    lines.append(f"\n  {h} serious, {m} worth fixing.")
    return "\n".join(lines)
