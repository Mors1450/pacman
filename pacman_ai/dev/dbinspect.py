"""Database inspection and migration preview for SQLite files (blueprint 605). The original file is never written.

* `inspect(path)` opens the database READ-ONLY (sqlite URI mode=ro) and lists tables and views with their columns, row counts
  and indexes.
* `preview(path, sql_file)` copies the database to a temporary folder, runs the migration script on the COPY inside one
  transaction, and reports what would change: added, dropped or altered tables, columns and row counts, or the error that
  stopped it. Then it deletes the copy. Applying a migration for real is left to the user's own tooling.
Other engines (Postgres, MySQL, SQL Server) need their own clients and credentials; they are not handled here.
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
from pathlib import Path
from ..paths import expand as _expand


def _connect_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def schema(con: sqlite3.Connection) -> dict[str, dict]:
    out = {}
    for name, kind in con.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        cols = [(r[1], r[2] or "", bool(r[3]), bool(r[5])) for r in con.execute(f'PRAGMA table_info("{name}")')]
        try:
            rows = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        except sqlite3.Error:
            rows = None
        idx = [r[1] for r in con.execute(f'PRAGMA index_list("{name}")')] if kind == "table" else []
        out[name] = {"kind": kind, "columns": cols, "rows": rows, "indexes": idx}
    return out


def _check(path) -> Path:
    p = Path(_expand(path))
    if not p.is_file():
        raise FileNotFoundError(f"{p} doesn't exist")
    with open(p, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise ValueError(f"{p.name} isn't a SQLite database")
    return p


def inspect(path) -> str:
    p = _check(path)
    con = _connect_ro(p)
    try:
        sc = schema(con)
    finally:
        con.close()
    if not sc:
        return f"{p.name}: an empty SQLite database (no tables)."
    out = [f"{p.name} ({p.stat().st_size:,} bytes, opened read-only): {len(sc)} table(s)/view(s)"]
    for name, t in sc.items():
        cols = ", ".join(f"{c}{' ' + ty if ty else ''}{' PK' if pk else ''}{' NOT NULL' if nn else ''}" for c, ty, nn, pk in t["columns"])
        out.append(f"  {t['kind']} {name} - {t['rows'] if t['rows'] is not None else '?'} row(s): {cols}"
                   + (f"; indexes: {', '.join(t['indexes'])}" if t["indexes"] else ""))
    return "\n".join(out)


def diff(before: dict, after: dict) -> list[str]:
    out = []
    for name in sorted(set(after) - set(before)):
        out.append(f"+ new {after[name]['kind']} {name} ({', '.join(c[0] for c in after[name]['columns'])})")
    for name in sorted(set(before) - set(after)):
        out.append(f"- DROPPED {before[name]['kind']} {name} ({before[name]['rows']} row(s) would be lost)")
    for name in sorted(set(before) & set(after)):
        b, a = before[name], after[name]
        bc, ac = {c[0]: c for c in b["columns"]}, {c[0]: c for c in a["columns"]}
        for c in ac.keys() - bc.keys():
            out.append(f"~ {name}: new column {c} {ac[c][1]}".rstrip())
        for c in bc.keys() - ac.keys():
            out.append(f"~ {name}: column {c} REMOVED")
        for c in ac.keys() & bc.keys():
            if ac[c][1] != bc[c][1]:
                out.append(f"~ {name}: column {c} type {bc[c][1] or '(none)'} -> {ac[c][1] or '(none)'}")
        if b["rows"] != a["rows"]:
            out.append(f"~ {name}: rows {b['rows']} -> {a['rows']}")
        for i in set(a["indexes"]) - set(b["indexes"]):
            out.append(f"~ {name}: new index {i}")
    return out


def preview(path, sql_file) -> str:
    p = _check(path)
    script = Path(_expand(sql_file))
    if not script.is_file():
        raise FileNotFoundError(f"{script} doesn't exist")
    sql = script.read_text(encoding="utf-8", errors="replace")
    tmp = Path(tempfile.mkdtemp(prefix="pm_mig_"))
    try:
        copy = tmp / p.name
        shutil.copy2(p, copy)
        con = sqlite3.connect(copy)
        try:
            before = schema(con)
            try:
                con.executescript("BEGIN;\n" + sql + "\nCOMMIT;")
            except sqlite3.Error as e:
                return (f"Migration preview of {script.name} on a COPY of {p.name}: it FAILED - {e}. "
                        "Nothing was changed; the original database was never opened for writing.")
            after = schema(con)
        finally:
            con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    changes = diff(before, after)
    head = f"Migration preview of {script.name} on a COPY of {p.name} (the original is untouched):"
    return "\n".join([head] + (changes or ["  no schema or row-count changes"]) +
                     (["Destructive: it drops data. Back up the database before running it for real."] if any(c.startswith("- DROPPED") or "REMOVED" in c for c in changes) else []))
