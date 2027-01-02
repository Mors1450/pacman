"""`Pakman.exe --upgrade-check --out result.json`: after installing a new version over an old one, check the new program
opens YOUR existing data (in %APPDATA%\\PacMan) and finds what the old version saved: memories (optionally a marker
memory named by PACMAN_UPGRADE_MARKER), the Vault file, settings, notes - and that the new version's own tables were added
to the old database. It changes nothing you can see: opening the database applies the same additions a normal first start
would. Used by windows/e2e.ps1 for the 'upgrade from the released v4' check; you can run it yourself too."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path


def run(out_path: str | None = None) -> int:
    from .. import __version__, paths
    home = paths.home()
    res: dict = {"version": __version__, "data_dir": str(home), "checks": []}

    def add(name, ok, detail=""):
        res["checks"].append({"name": name, "status": "pass" if ok else "fail", "detail": str(detail)[:300]})

    dbf = home / "pacman.db"
    add("old database is there", dbf.is_file(), dbf)
    before = {}
    if dbf.is_file():
        with sqlite3.connect(dbf) as c:
            before = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            try:
                res["memories_before"] = c.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            except sqlite3.Error as e:
                res["memories_before"] = f"unreadable: {e}"
    cfg = home / "config.json"
    try:
        json.loads(cfg.read_text(encoding="utf-8"))
        add("old settings still read", True, cfg)
    except (OSError, ValueError) as e:
        add("old settings still read", False, e)
    vault_before = (home / "vault.enc").read_bytes() if (home / "vault.enc").is_file() else None

    from ..cli import make_app
    try:
        app = make_app(prompt_vault=False)
    except Exception as e:  # noqa: BLE001 - the thing this check exists to catch
        add("new version opens the old data", False, f"{type(e).__name__}: {e}")
        return _done(res, out_path)
    add("new version opens the old data", True, home)
    try:
        n = app.db.query("SELECT COUNT(*) AS n FROM memories")[0]["n"]
        add("memories kept", res.get("memories_before") in (None, n) or n >= int(res.get("memories_before") or 0),
            f"{n} now, {res.get('memories_before')} before")
        marker = os.environ.get("PACMAN_UPGRADE_MARKER", "").strip()
        if marker:
            hits = app.memory.search(marker, k=5)
            add("the old version's memory is found by search", any(marker in str(h.get("text", "")) for h in hits),
                f"searched for {marker!r}: {len(hits)} hit(s)")
        after = {r["name"] for r in app.db.query("SELECT name FROM sqlite_master WHERE type='table'")}
        new_tables = sorted(after - before)
        add("new version's tables added to the old database", "list_items" in after and before <= after,
            f"{len(new_tables)} added (e.g. {', '.join(new_tables[:6])}); none removed" if before <= after else
            f"tables went missing: {sorted(before - after)}")
        add("audit log still verifies", bool(app.audit.verify()), "")
        if vault_before is not None:
            now = (home / "vault.enc").read_bytes() if (home / "vault.enc").is_file() else b""
            add("Vault file kept, unchanged and still locked", now == vault_before and app.vault.locked, f"{len(now)} bytes")
    except Exception as e:  # noqa: BLE001
        add("reading the old data", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            app.stop_services()
        except Exception:  # noqa: BLE001
            pass
    return _done(res, out_path)


def _done(res: dict, out_path: str | None) -> int:
    res["failed"] = sum(c["status"] == "fail" for c in res["checks"])
    res["passed"] = sum(c["status"] == "pass" for c in res["checks"])
    text = json.dumps(res, indent=2)
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8")
    print(text)
    sys.stdout.flush()
    return 1 if res["failed"] else 0
