"""A small, strict JSON Schema subset validator (stdlib only).

Used for skill manifests, skill parameters and MCP tool inputs. Supported keywords: type, enum, const, properties, required,
additionalProperties, items, minItems, maxItems, minLength, maxLength, pattern, minimum, maximum, exclusiveMinimum,
exclusiveMaximum, anyOf, oneOf. Unknown keywords are ignored (they never make something pass that would otherwise fail).
"""
from __future__ import annotations

import json
import re

MAX_DEPTH = 24
_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "null": lambda v: v is None,
}


def validate(value, schema, path: str = "$", _depth: int = 0) -> list[str]:
    """Return a list of human-readable problems (empty = valid)."""
    if not isinstance(schema, dict) or not schema:
        return []
    if _depth > MAX_DEPTH:
        return [f"{path}: nested too deeply"]
    errs: list[str] = []
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_TYPES.get(x, lambda v: False)(value) for x in types):
            return [f"{path}: expected {' or '.join(map(str, types))}, got {_kind(value)}"]
    if "enum" in schema and isinstance(schema["enum"], list) and value not in schema["enum"]:
        errs.append(f"{path}: must be one of {', '.join(json.dumps(e) for e in schema['enum'][:12])}")
    if "const" in schema and value != schema["const"]:
        errs.append(f"{path}: must be {json.dumps(schema['const'])}")
    if isinstance(value, str):
        if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
            errs.append(f"{path}: shorter than {schema['minLength']} characters")
        if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']} characters")
        pat = schema.get("pattern")
        if isinstance(pat, str):
            try:
                if not re.search(pat, value):
                    errs.append(f"{path}: does not match the required pattern")
            except re.error:
                errs.append(f"{path}: the schema's pattern is invalid")
    if _TYPES["number"](value):
        for key, bad in (("minimum", lambda v, m: v < m), ("maximum", lambda v, m: v > m),
                         ("exclusiveMinimum", lambda v, m: v <= m), ("exclusiveMaximum", lambda v, m: v >= m)):
            m = schema.get(key)
            if _TYPES["number"](m) and bad(value, m):
                errs.append(f"{path}: violates {key} {m}")
    if isinstance(value, list):
        if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
            errs.append(f"{path}: needs at least {schema['minItems']} items")
        if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
            errs.append(f"{path}: allows at most {schema['maxItems']} items")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value):
                errs += validate(item, schema["items"], f"{path}[{i}]", _depth + 1)
    if isinstance(value, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for req in schema.get("required") or []:
            if isinstance(req, str) and req not in value:
                errs.append(f"{path}: missing required '{req}'")
        extra = schema.get("additionalProperties", True)
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}", _depth + 1)
            elif extra is False:
                errs.append(f"{path}: unexpected property '{k}'")
            elif isinstance(extra, dict):
                errs += validate(v, extra, f"{path}.{k}", _depth + 1)
    for key in ("anyOf", "oneOf"):
        subs = schema.get(key)
        if isinstance(subs, list) and subs:
            passing = sum(1 for s in subs if not validate(value, s, path, _depth + 1))
            if passing == 0 or (key == "oneOf" and passing > 1):
                errs.append(f"{path}: does not match {'exactly one' if key == 'oneOf' else 'any'} of the allowed forms")
    return errs


def coerce(value, schema):
    """Models and forms send everything as text. Convert a string to the schema's declared scalar/JSON type when that is
    unambiguous; anything that does not convert cleanly is returned unchanged (validation then reports it)."""
    if not isinstance(value, str) or not isinstance(schema, dict):
        return value
    t = schema.get("type")
    s = value.strip()
    try:
        if t == "integer" and re.fullmatch(r"-?\d{1,18}", s):
            return int(s)
        if t == "number" and re.fullmatch(r"-?\d{1,18}(\.\d+)?([eE][-+]?\d+)?", s):
            return float(s) if any(c in s for c in ".eE") else int(s)
        if t == "boolean" and s.lower() in ("true", "false", "yes", "no", "1", "0", "on", "off"):
            return s.lower() in ("true", "yes", "1", "on")
        if t in ("object", "array") and s[:1] in "{[":
            v = json.loads(s)
            if _TYPES[t](v):
                return v
    except (ValueError, KeyError):
        pass
    return value


def _kind(v) -> str:
    for name in ("boolean", "integer", "number", "string", "array", "object", "null"):
        if _TYPES[name](v):
            return name
    return type(v).__name__
