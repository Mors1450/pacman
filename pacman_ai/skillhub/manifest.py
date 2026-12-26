"""Skill manifests: what a skill IS, what it may do, and a hash of exactly what was reviewed.

A skill is a folder. It is described by `skill.json` (full manifest) and/or `SKILL.md` (the open SKILL.md-with-frontmatter format:
`name` + `description`, optional extra keys; the body is guidance text). Three kinds:

  instructions  text guidance shown to the model when a request matches. Never executed; grants nothing.
  workflow      a saved sequence of EXISTING Pakman tools with typed parameters. Each step must be covered by a declared
                permission; every step still goes through the Guardian.
  code          a Python or PowerShell entry script. Runs only in the Windows sandbox (dev/sandbox.py + Job Object), always asks.

Permissions are tool-name patterns (e.g. "system.volume", "note.*"). A skill can only reach tools its manifest names, and some
tools can never be delegated to a skill at all (FORBIDDEN): managing skills/plugins/MCP, the vault, permissions, self-modification,
emergency stop, shell/sandbox/admin execution.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from . import schema

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
VERSION_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,6}(?:[-+][0-9A-Za-z.-]{1,32})?$")
PERM_RE = re.compile(r"^[a-z0-9_*]+(?:\.[a-z0-9_*]+){0,3}$")
PARAM_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
TEMPLATE_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
KINDS = ("instructions", "workflow", "code")
LANGS = {"python": (".py",), "powershell": (".ps1",)}
CODE_PERMISSION = "code.execute"

# Tools a skill can never be given, whatever its manifest says.
FORBIDDEN = ("skills.*", "skillpack.*", "skill.*", "plugin.*", "mcp.*", "vault.*", "perm.*", "permission*", "self.*",
             "evolve.*", "estop.*", "resume*", "mode.set", "pacman.quit", "terminal.*", "sandbox.*", "admin.*", "git.run",
             "integration.call", "code.build", "dev.debug", "dev.test", "security.ack", "security.baseline", "selftrain.*",
             "protocol.save", "protocol.delete", "trigger.*", "schedule.*", "audit.*", "backup.restore")
# Argument names that end up as code or a command line: a template placeholder can never be put into them.
SHELLISH_ARGS = {"command", "cmd", "code", "script", "args", "argv", "shell", "query_sql", "sql"}

TEXT_EXT = {".md", ".txt", ".json", ".py", ".ps1", ".csv", ".yaml", ".yml"}
DATA_EXT = {".png", ".jpg", ".jpeg", ".gif"}
BARE_NAMES = {"LICENSE", "NOTICE", "README", "AUTHORS", "CHANGELOG"}
MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES, MAX_DEPTH, MAX_PATH = 200, 2 * 1024 * 1024, 8 * 1024 * 1024, 8, 200
FILE_ATTRIBUTE_REPARSE_POINT = 0x400

PARAM_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "type": {"enum": ["string", "integer", "number", "boolean"]}, "description": {"type": "string", "maxLength": 300},
    "required": {"type": "boolean"}, "default": {"type": ["string", "integer", "number", "boolean"]},
    "enum": {"type": "array", "maxItems": 50}, "maxLength": {"type": "integer", "minimum": 1, "maximum": 20000},
    "pattern": {"type": "string", "maxLength": 200}, "minimum": {"type": "number"}, "maximum": {"type": "number"}}}

MANIFEST_SCHEMA = {
    "type": "object", "required": ["name", "version", "description", "kind"],
    "properties": {
        "name": {"type": "string", "pattern": NAME_RE.pattern},
        "version": {"type": "string", "pattern": VERSION_RE.pattern},
        "description": {"type": "string", "minLength": 8, "maxLength": 400},
        "kind": {"enum": list(KINDS)},
        "author": {"type": "string", "maxLength": 120}, "license": {"type": "string", "maxLength": 60},
        "homepage": {"type": "string", "maxLength": 300},
        "triggers": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 2, "maxLength": 80}},
        "examples": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 2, "maxLength": 200}},
        "permissions": {"type": "array", "maxItems": 30, "items": {"type": "string", "pattern": PERM_RE.pattern}},
        "dependencies": {"type": "object", "additionalProperties": False, "properties": {
            "tools": {"type": "array", "maxItems": 30, "items": {"type": "string", "maxLength": 80}},
            "skills": {"type": "array", "maxItems": 10, "items": {"type": "string", "pattern": NAME_RE.pattern}},
            "pakman": {"type": "string", "maxLength": 20}}},
        "params": {"type": "object", "additionalProperties": PARAM_SCHEMA},
        "steps": {"type": "array", "minItems": 1, "maxItems": 20, "items": {
            "type": "object", "required": ["tool"], "additionalProperties": False, "properties": {
                "tool": {"type": "string", "pattern": r"^[a-z0-9_]+(\.[a-z0-9_]+){1,3}$"},
                "args": {"type": "object", "additionalProperties": {"type": ["string", "integer", "number", "boolean"]}},
                "note": {"type": "string", "maxLength": 200}}}},
        "entry": {"type": "object", "required": ["language", "file"], "additionalProperties": False, "properties": {
            "language": {"enum": list(LANGS)}, "file": {"type": "string", "maxLength": 120},
            "timeout": {"type": "number", "minimum": 1, "maximum": 120}, "mem_mb": {"type": "integer", "minimum": 64, "maximum": 4096}}},
        "tests": {"type": "array", "maxItems": 20, "items": {"type": "object", "additionalProperties": False, "properties": {
            "name": {"type": "string", "maxLength": 80}, "params": {"type": "object"},
            "expect_ok": {"type": "boolean"}, "expect_contains": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
            "expect_tools": {"type": "array", "items": {"type": "string"}, "maxItems": 20}}}},
        "instructions": {"type": "string", "maxLength": 20000},
    },
}


class ManifestError(ValueError):
    pass


# ---------------------------------------------------------------- files

def _is_link(p: Path) -> bool:
    st = p.lstat()
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def list_files(root: Path) -> list[tuple[str, Path]]:
    """[(posix relative path, absolute path)] of every file, after enforcing the folder rules. Raises ManifestError."""
    root = Path(root)
    if _is_link(root) or not root.is_dir():
        raise ManifestError("the skill must be a real folder (not a link)")
    out, total = [], 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        d = Path(dirpath)
        for name in list(dirnames):
            sub = d / name
            if _is_link(sub):
                raise ManifestError(f"'{sub.relative_to(root).as_posix()}' is a link/junction - not allowed in a skill")
            if name in ("__pycache__", ".git"):
                raise ManifestError(f"remove the '{name}' folder from the skill first")
        for name in filenames:
            p = d / name
            rel = p.relative_to(root).as_posix()
            if _is_link(p):
                raise ManifestError(f"'{rel}' is a link - not allowed in a skill")
            if len(rel) > MAX_PATH or rel.count("/") >= MAX_DEPTH:
                raise ManifestError(f"'{rel[:80]}' is nested too deeply")
            ext = p.suffix.lower()
            if ext not in TEXT_EXT | DATA_EXT and not (ext == "" and name.upper() in BARE_NAMES):
                raise ManifestError(f"'{rel}': {ext or 'files without an extension'} can't be part of a skill "
                                    "(allowed: text, json, Python, PowerShell, csv, yaml and images; no programs or other scripts)")
            size = p.stat().st_size
            if size > MAX_FILE_BYTES:
                raise ManifestError(f"'{rel}' is bigger than {MAX_FILE_BYTES // 1024 // 1024} MB")
            total += size
            out.append((rel, p))
            if len(out) > MAX_FILES or total > MAX_TOTAL_BYTES:
                raise ManifestError("the skill is too big (at most 200 files and 8 MB)")
    out.sort(key=lambda x: x[0])
    return out


def content_hash(root: Path) -> str:
    """SHA-256 over every file's relative path and bytes. Same folder -> same hash on every PC."""
    h = hashlib.sha256()
    for rel, p in list_files(root):
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()


# ---------------------------------------------------------------- SKILL.md

def _scalar(v: str):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in re.split(r",\s*", v[1:-1].strip()) if x.strip()]
    return v


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """The small YAML subset SKILL.md files use: `key: value`, `key: [a, b]`, and `key:` followed by `  - item` lines.
    Nested maps are kept only as raw text (they are ignored)."""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        return {}, text.strip()
    meta: dict = {}
    key = None
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and key is not None:
            if not isinstance(meta.get(key), list):
                meta[key] = []
            meta[key].append(_scalar(item.group(1)))
            continue
        kv = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if kv:
            key = kv.group(1).strip().lower()
            meta[key] = _scalar(kv.group(2)) if kv.group(2).strip() else ""
        elif line.startswith((" ", "\t")):
            continue                                        # nested mapping: ignored
        else:
            key = None
    return meta, m.group(2).strip()


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:48]
    return s if len(s) >= 2 else ""


def load(root: Path) -> tuple[dict, list[str]]:
    """Read a skill folder into a normalised manifest dict. Returns (manifest, notes). Raises ManifestError."""
    root = Path(root)
    notes: list[str] = []
    man: dict = {}
    jf, mf = root / "skill.json", root / "SKILL.md"
    if jf.is_file():
        try:
            man = json.loads(jf.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ManifestError(f"skill.json is not valid JSON ({e})") from None
        if not isinstance(man, dict):
            raise ManifestError("skill.json must be a JSON object")
    if mf.is_file():
        meta, body = parse_frontmatter(mf.read_text(encoding="utf-8", errors="replace"))
        if not man:
            name = _slug(meta.get("name") or "")
            if not name:
                h = re.search(r"^#\s+(.+)$", body, re.M)
                name = _slug(h.group(1)) if h else ""
            if not name:
                raise ManifestError("SKILL.md needs '---\\nname: ...\\ndescription: ...\\n---' at the top")
            desc = str(meta.get("description") or "").strip()
            if len(desc) < 8:
                desc = re.sub(r"\s+", " ", re.sub(r"[#*`>-]", " ", body)).strip()[:240]
            man = {"name": name, "version": str(meta.get("version") or "0.1.0"), "description": desc, "kind": "instructions"}
            for k in ("triggers", "examples", "permissions"):
                if isinstance(meta.get(k), list):
                    man[k] = [str(x) for x in meta[k]]
            for k in ("author", "license", "homepage"):
                if isinstance(meta.get(k), str) and meta[k]:
                    man[k] = meta[k]
            if "allowed-tools" in meta:
                notes.append("'allowed-tools' names another app's tools; Pakman ignores it (this skill gets no tool access)")
            if man["version"] == "0.1.0" and "version" not in meta:
                notes.append("no version in SKILL.md; treated as 0.1.0")
        if not man.get("instructions"):
            man["instructions"] = body[:20000]
    if not man:
        raise ManifestError("no skill.json or SKILL.md found in that folder")
    return man, notes


def validate(man: dict, root: Path | None = None, registry=None) -> tuple[list[str], list[str]]:
    """(errors, warnings). Errors block install; warnings are shown at review."""
    errors = schema.validate(man, MANIFEST_SCHEMA)
    warnings: list[str] = []
    if errors:
        return errors, warnings
    kind = man["kind"]
    perms = man.get("permissions") or []
    for p in perms:
        if p in ("*", "*.*", "*.*.*") or p.startswith("*"):
            errors.append(f"permission '{p}' is a blanket grant; name the tools (or one tool family like 'note.*')")
        elif p != CODE_PERMISSION and any(fnmatch.fnmatchcase(p, f) or fnmatch.fnmatchcase(f.rstrip("*") + "x", p) for f in FORBIDDEN):
            errors.append(f"permission '{p}' covers tools a skill may never use (skills, plugins, MCP, vault, permissions, "
                          "self-modification, shell/admin execution)")
    params = man.get("params") or {}
    for pn in params:
        if not PARAM_RE.match(pn):
            errors.append(f"parameter name '{pn}' must be lower_snake_case")
    if kind == "workflow":
        if not man.get("steps"):
            errors.append("a workflow skill needs 'steps'")
        for i, st in enumerate(man.get("steps") or [], 1):
            tool = st["tool"]
            if forbidden(tool):
                errors.append(f"step {i}: '{tool}' can never be used by a skill")
            elif not permitted(tool, perms):
                errors.append(f"step {i}: '{tool}' is not covered by the skill's declared permissions")
            if registry is not None and registry.get(tool) is None:
                warnings.append(f"step {i}: this Pakman has no tool called '{tool}' (the step will fail)")
            for an, av in (st.get("args") or {}).items():
                used = TEMPLATE_RE.findall(av) if isinstance(av, str) else []
                for u in used:
                    if u not in params:
                        errors.append(f"step {i}: '{{{{{u}}}}}' is not a declared parameter")
                if used and an.lower() in SHELLISH_ARGS:
                    errors.append(f"step {i}: a parameter can't be put into '{an}' (that would build a command from text)")
    elif man.get("steps"):
        errors.append("only workflow skills may have 'steps'")
    if kind == "code":
        if CODE_PERMISSION not in perms:
            errors.append(f"a code skill must declare the '{CODE_PERMISSION}' permission")
        ent = man.get("entry")
        if not ent:
            errors.append("a code skill needs 'entry' (language + file)")
        elif root is not None:
            f = ent["file"]
            if f.startswith(("/", "\\")) or ".." in re.split(r"[\\/]", f) or re.match(r"^[A-Za-z]:", f):
                errors.append("entry.file must be a path inside the skill folder")
            elif not (Path(root) / f).is_file():
                errors.append(f"entry file '{f}' is missing")
            elif Path(f).suffix.lower() not in LANGS[ent["language"]]:
                errors.append(f"entry file '{f}' does not match language {ent['language']}")
    else:
        if man.get("entry"):
            errors.append("only code skills may have 'entry'")
        if CODE_PERMISSION in perms:
            errors.append(f"'{CODE_PERMISSION}' only makes sense for code skills")
    if kind == "instructions" and perms:
        warnings.append("instruction skills can't use permissions (they are text only); the declared permissions are ignored")
    if registry is not None:
        for t in (man.get("dependencies") or {}).get("tools") or []:
            if registry.get(t) is None:
                warnings.append(f"needs the tool '{t}', which this Pakman doesn't have")
    return errors, warnings


def forbidden(tool: str) -> bool:
    return any(fnmatch.fnmatchcase(tool, f) for f in FORBIDDEN)


def permitted(tool: str, perms: list[str]) -> bool:
    """A tool is reachable only when a declared permission pattern names it, and it is not forbidden."""
    if forbidden(tool):
        return False
    return any(p != CODE_PERMISSION and fnmatch.fnmatchcase(tool, p) for p in perms)


def param_schema(man: dict) -> dict:
    props, req = {}, []
    for name, spec in (man.get("params") or {}).items():
        s = {k: v for k, v in spec.items() if k in ("type", "enum", "maxLength", "pattern", "minimum", "maximum")}
        s.setdefault("type", "string")
        if s["type"] == "string":
            s.setdefault("maxLength", 500)
        props[name] = s
        if spec.get("required"):
            req.append(name)
    return {"type": "object", "properties": props, "required": req, "additionalProperties": False}


def bind_params(man: dict, given: dict | None) -> dict:
    """Fill defaults, coerce text to the declared types and validate. Raises ManifestError with every problem."""
    sch = param_schema(man)
    vals = {}
    for name, spec in (man.get("params") or {}).items():
        if given and name in given:
            vals[name] = schema.coerce(given[name], sch["properties"][name])
        elif "default" in spec:
            vals[name] = spec["default"]
    for k in (given or {}):
        if k not in vals:
            vals[k] = given[k]
    errs = schema.validate(vals, sch, "params")
    if errs:
        raise ManifestError("; ".join(errs[:6]))
    return vals


def render_args(args: dict, values: dict) -> dict:
    """Substitute {{param}} placeholders. A value that is exactly one placeholder keeps its type."""
    out = {}
    for k, v in (args or {}).items():
        if isinstance(v, str):
            whole = TEMPLATE_RE.fullmatch(v.strip())
            if whole:
                out[k] = values.get(whole.group(1), "")
            else:
                out[k] = TEMPLATE_RE.sub(lambda m: str(values.get(m.group(1), "")), v)
        else:
            out[k] = v
    return out
