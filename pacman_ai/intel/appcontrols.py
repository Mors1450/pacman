"""App-specific control memory (desktop operator): when a UI action by NAME works in an app, Pakman remembers which control
that was in that program (its stable AutomationId and type), so the next time the same words are used in the same app and
the name alone no longer finds exactly one control (renamed label, translated UI, a second control with the same name),
the remembered control is tried - and still acted on through UIA, resolved fresh in that app's own process and checked
like any other action. It is a memory of WHERE, never a replay of WHAT: no values, no sequences, nothing typed.
Programs are keyed by executable name; entries can be listed and forgotten per app."""
from __future__ import annotations

import time


def _key(text: str) -> str:
    return " ".join(str(text or "").lower().replace("&", "").split())[:120]


class AppControls:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS app_controls(exe TEXT, said TEXT, type TEXT, aid TEXT, name TEXT, uses INTEGER, "
                  "last REAL, PRIMARY KEY(exe, said, type));")

    def learn(self, exe: str, said: str, type_: str, aid: str, name: str = "") -> None:
        if not exe or not said or not aid or len(aid) > 200:
            return
        self.db.run("INSERT INTO app_controls(exe, said, type, aid, name, uses, last) VALUES(?,?,?,?,?,1,?) "
                    "ON CONFLICT(exe, said, type) DO UPDATE SET aid=excluded.aid, name=excluded.name, uses=uses+1, last=excluded.last",
                    (exe.lower(), _key(said), str(type_ or ""), str(aid), str(name or "")[:120], time.time()))

    def recall(self, exe: str, said: str, type_: str = "") -> dict | None:
        r = self.db.one("SELECT * FROM app_controls WHERE exe=? AND said=? AND type=?", (str(exe).lower(), _key(said), str(type_ or "")))
        if r is None and not type_:
            r = self.db.one("SELECT * FROM app_controls WHERE exe=? AND said=? ORDER BY last DESC LIMIT 1", (str(exe).lower(), _key(said)))
        return dict(r) if r else None

    def listing(self, exe: str = "") -> list[dict]:
        q = "SELECT * FROM app_controls" + (" WHERE exe=?" if exe else "") + " ORDER BY exe, last DESC LIMIT 200"
        return [dict(r) for r in self.db.query(q, (exe.lower(),) if exe else ())]

    def forget(self, exe: str = "") -> int:
        n = len(self.listing(exe))
        self.db.run("DELETE FROM app_controls" + (" WHERE exe=?" if exe else ""), (exe.lower(),) if exe else ())
        return n

    def describe(self, exe: str = "") -> str:
        rows = self.listing(exe)
        if not rows:
            return "I haven't learned any app controls yet." if not exe else f"I haven't learned any controls in {exe}."
        out = []
        for r in rows[:40]:
            out.append(f"  {r['exe']}: '{r['said']}' -> #{r['aid']}" + (f" ({r['type']})" if r["type"] else "") + f", worked {r['uses']}x")
        return "Controls I've learned (where, never what to type):\n" + "\n".join(out)
