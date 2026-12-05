"""Customers and deals: a small, honest business tracker that lives in your local database.

Builds on contacts (ext/messaging.py). Each deal has a stage - lead, contacted, quoted, negotiating, won, lost - a value and notes; every
call/email/meeting/message is logged against the person so PacMan can tell you WHO TO FOLLOW UP WITH and what your pipeline is worth.
It does bookkeeping and reminders. It does not move money, send anything by itself or promise a forecast: "weighted value" is just
value x a rough win-chance per stage that you can change (crm.stage_odds)."""
from __future__ import annotations

import re
import time

from .money import money, to_cents

STAGES = ("lead", "contacted", "quoted", "negotiating", "won", "lost")
OPEN = STAGES[:4]
ODDS = {"lead": 0.1, "contacted": 0.2, "quoted": 0.4, "negotiating": 0.7}
KINDS = ("call", "email", "meeting", "message", "note", "text", "visit")
DAY = 86400.0


def stage_of(text: str) -> str | None:
    t = (text or "").strip().lower()
    syn = {"new": "lead", "prospect": "lead", "contact": "contacted", "reached out": "contacted", "quote": "quoted", "proposal": "quoted",
           "proposed": "quoted", "negotiation": "negotiating", "negotiate": "negotiating", "close": "won", "closed": "won", "win": "won",
           "signed": "won", "paid": "won", "dead": "lost", "lose": "lost", "cold": "lost", "dropped": "lost"}
    t = syn.get(t, t)
    return t if t in STAGES else None


def ago(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return "never"
    d = ((now or time.time()) - ts) / DAY
    if d < 1:
        return "today"
    if d < 2:
        return "yesterday"
    return f"{int(d)} days ago"


class CRM:
    def __init__(self, db, contacts, cfg=None, now=time.time):
        self.db, self.contacts, self.cfg, self.now = db, contacts, cfg, now
        db.script("""CREATE TABLE IF NOT EXISTS deals(id INTEGER PRIMARY KEY, contact_id INTEGER, title TEXT, stage TEXT, cents INTEGER DEFAULT 0,
                     notes TEXT, created REAL, updated REAL, closed REAL, next_step TEXT, next_due REAL);
                     CREATE TABLE IF NOT EXISTS interactions(id INTEGER PRIMARY KEY, contact_id INTEGER, ts REAL, kind TEXT, note TEXT);
                     CREATE INDEX IF NOT EXISTS inter_c ON interactions(contact_id, ts);
                     CREATE INDEX IF NOT EXISTS deals_c ON deals(contact_id, stage);""")

    def _cfg(self, key: str, default):
        try:
            return self.cfg.get(key, default) if self.cfg else default
        except Exception:  # noqa: BLE001
            return default

    def _contact(self, who: str) -> dict:
        c = self.contacts.find(who)
        if c:
            return c
        many = self.contacts.ambiguous(who)
        if len(many) > 1:
            raise ValueError(f"which {who}? " + ", ".join(many))
        raise ValueError(f"I don't have a contact called {who}. Say 'add contact {who}' first.")

    # ------------------------------------------------------------------ interactions
    def log(self, who: str, kind: str = "note", note: str = "") -> str:
        c = self._contact(who)
        kind = (kind or "note").lower().strip()
        if kind not in KINDS:
            raise ValueError("kind must be one of: " + ", ".join(KINDS))
        self.db.run("INSERT INTO interactions(contact_id,ts,kind,note) VALUES(?,?,?,?)", (c["id"], self.now(), kind, (note or "")[:500]))
        if kind != "note":
            self.contacts.touched(c["id"], self.now())
        return f"Logged {kind} with {c['name']}."

    def note_sent(self, contact: dict, via: str, text: str) -> None:
        """Called after a message goes out, so it shows up in the customer's history automatically."""
        if contact.get("id"):
            self.db.run("INSERT INTO interactions(contact_id,ts,kind,note) VALUES(?,?,?,?)",
                        (contact["id"], self.now(), "message", f"{via}: {text[:200]}"))

    # ------------------------------------------------------------------ deals
    def add(self, who: str, title: str, value="0", stage: str = "lead", next_step: str = "", notes: str = "") -> str:
        c = self._contact(who)
        title = (title or "").strip()
        if not title:
            raise ValueError("what's the deal for? (a short title)")
        st = stage_of(stage)
        if not st:
            raise ValueError("stage must be one of: " + ", ".join(STAGES))
        cents = abs(to_cents(value)) if str(value).strip() else 0
        dup = self.db.one("SELECT id FROM deals WHERE contact_id=? AND lower(title)=lower(?) AND stage IN ('lead','contacted','quoted','negotiating')", (c["id"], title))
        if dup:
            raise ValueError(f"{c['name']} already has an open deal called '{title}' (#{dup['id']}).")
        t = self.now()
        did = self.db.run("INSERT INTO deals(contact_id,title,stage,cents,notes,created,updated,next_step) VALUES(?,?,?,?,?,?,?,?)",
                          (c["id"], title[:120], st, cents, notes[:500], t, t, next_step[:200]))
        return f"Deal #{did}: {title} with {c['name']}, {money(cents)}, stage {st}."

    def _deal(self, ref: str) -> dict:
        ref = str(ref).strip().lstrip("#")
        row = self.db.one("SELECT * FROM deals WHERE id=?", (int(ref),)) if ref.isdigit() else None
        if row:
            return row
        rows = self.db.query("SELECT d.*, c.name AS cname FROM deals d JOIN contacts c ON c.id=d.contact_id WHERE d.stage IN ('lead','contacted','quoted','negotiating') "
                             "AND (lower(d.title) LIKE ? OR lower(c.name) LIKE ?)", (f"%{ref.lower()}%", f"%{ref.lower()}%"))
        if len(rows) == 1:
            return rows[0]
        if not rows:
            raise ValueError(f"no open deal matches '{ref}'")
        raise ValueError("which deal? " + "; ".join(f"#{r['id']} {r['title']}" for r in rows[:5]))

    def move(self, ref: str, stage: str, note: str = "") -> str:
        d = self._deal(ref)
        st = stage_of(stage)
        if not st:
            raise ValueError("stage must be one of: " + ", ".join(STAGES))
        t = self.now()
        self.db.run("UPDATE deals SET stage=?, updated=?, closed=? WHERE id=?", (st, t, t if st in ("won", "lost") else None, d["id"]))
        self.db.run("INSERT INTO interactions(contact_id,ts,kind,note) VALUES(?,?,?,?)", (d["contact_id"], t, "note", f"deal '{d['title']}' -> {st}" + (f": {note}" if note else "")))
        who = self.db.one("SELECT name FROM contacts WHERE id=?", (d["contact_id"],))["name"]
        extra = f" Nice - {money(d['cents'])} won." if st == "won" and d["cents"] else ""
        return f"Deal #{d['id']} ({d['title']}, {who}) is now {st}.{extra}"

    def update(self, ref: str, value: str = "", next_step: str = "", notes: str = "") -> str:
        d = self._deal(ref)
        if value:
            self.db.run("UPDATE deals SET cents=? WHERE id=?", (abs(to_cents(value)), d["id"]))
        if next_step:
            self.db.run("UPDATE deals SET next_step=? WHERE id=?", (next_step[:200], d["id"]))
        if notes:
            self.db.run("UPDATE deals SET notes=? WHERE id=?", (notes[:500], d["id"]))
        self.db.run("UPDATE deals SET updated=? WHERE id=?", (self.now(), d["id"]))
        return f"Updated deal #{d['id']}."

    def deals(self, stage: str = "") -> str:
        st = stage_of(stage) if stage else None
        if stage and not st and stage.lower() not in ("open", "all"):
            raise ValueError("stage must be one of: " + ", ".join(STAGES) + ", open, all")
        rows = self.db.query("SELECT d.*, c.name AS cname FROM deals d JOIN contacts c ON c.id=d.contact_id ORDER BY d.updated DESC")
        if st:
            rows = [r for r in rows if r["stage"] == st]
        elif stage.lower() != "all":
            rows = [r for r in rows if r["stage"] in OPEN]
        if not rows:
            return "No deals" + (f" in '{st}'" if st else "") + " yet. Say 'new deal with Dana, website redesign, 2000 dollars'."
        return "\n".join(f"#{r['id']} [{r['stage']}] {r['title']} - {r['cname']} - {money(r['cents'])}" + (f"  next: {r['next_step']}" if r["next_step"] else "") for r in rows)

    # ------------------------------------------------------------------ the numbers
    def pipeline(self) -> str:
        rows = self.db.query("SELECT stage, count(*) AS n, coalesce(sum(cents),0) AS v FROM deals GROUP BY stage")
        by = {r["stage"]: r for r in rows}
        odds = {k: float(self._cfg(f"crm.odds.{k}", v)) for k, v in ODDS.items()}
        lines, total, weighted = [], 0, 0.0
        for s in OPEN:
            r = by.get(s)
            if r and r["n"]:
                lines.append(f"  {s:12} {r['n']:>2} deal{'s' if r['n'] != 1 else ' '}  {money(r['v'])}")
                total += r["v"]
                weighted += r["v"] * odds[s]
        if not lines:
            head = "Nothing open in the pipeline."
        else:
            head = f"Open pipeline: {money(total)} across {sum(by[s]['n'] for s in OPEN if s in by)} deals (rough weighted value {money(int(weighted))}, using the win-chances in crm.odds).\n" + "\n".join(lines)
        month = time.strftime("%Y-%m-01", time.localtime(self.now()))
        start = time.mktime(time.strptime(month, "%Y-%m-%d"))
        won = self.db.one("SELECT count(*) AS n, coalesce(sum(cents),0) AS v FROM deals WHERE stage='won' AND closed>=?", (start,))
        lost = self.db.one("SELECT count(*) AS n FROM deals WHERE stage='lost' AND closed>=?", (start,))
        return head + f"\nThis month: {won['n']} won ({money(won['v'])}), {lost['n']} lost."

    def followups(self, limit: int = 8) -> list[dict]:
        """Who needs a nudge: people with an open deal untouched for `crm.followup_days`, customers/leads gone quiet, deals with a next step due."""
        now = self.now()
        quiet = float(self._cfg("crm.followup_days", 7)) * DAY
        stale = float(self._cfg("crm.stale_days", 21)) * DAY
        out: dict[int, dict] = {}
        for d in self.db.query("SELECT d.*, c.name AS cname, c.last_contact AS lc FROM deals d JOIN contacts c ON c.id=d.contact_id WHERE d.stage IN ('lead','contacted','quoted','negotiating')"):
            last = max(d["lc"] or 0, d["updated"] or 0)
            if d["next_due"] and d["next_due"] <= now:
                out[d["contact_id"]] = {"name": d["cname"], "why": f"next step due: {d['next_step'] or d['title']}", "rank": 0}
            elif now - last >= quiet:
                out.setdefault(d["contact_id"], {"name": d["cname"], "why": f"open deal '{d['title']}' ({d['stage']}, {money(d['cents'])}) - last contact {ago(last, now)}", "rank": 1 if d["stage"] in ("quoted", "negotiating") else 2})
        for c in self.db.query("SELECT * FROM contacts WHERE lower(coalesce(tags,'')) LIKE '%customer%' OR lower(coalesce(tags,'')) LIKE '%lead%'"):
            if c["id"] in out:
                continue
            last = c["last_contact"] or c["created"] or 0
            if now - last >= stale:
                out[c["id"]] = {"name": c["name"], "why": f"{(c['tags'] or 'customer')} - last contact {ago(last, now)}", "rank": 3}
        return sorted(out.values(), key=lambda x: x["rank"])[:limit]

    def followup_text(self) -> str:
        f = self.followups()
        return "\n".join(f"- {x['name']}: {x['why']}" for x in f) if f else "Nobody needs a follow-up right now."

    def overdue_invoices(self) -> list[dict]:
        try:
            return self.db.query("SELECT * FROM invoices WHERE paid=0 AND due<?", (time.strftime("%Y-%m-%d", time.localtime(self.now())),))
        except Exception:  # noqa: BLE001 - the invoices table belongs to the money module
            return []

    def customer(self, who: str) -> str:
        c = self._contact(who)
        bits = [b for b in (c["phone"], c["email"], c["handle"], c["tags"] and f"[{c['tags']}]") if b]
        out = [f"{c['name']}: " + (", ".join(bits) or "(no details)") + f" - last contact {ago(c['last_contact'], self.now())}"]
        if c["notes"]:
            out.append("Notes: " + c["notes"])
        for d in self.db.query("SELECT * FROM deals WHERE contact_id=? ORDER BY updated DESC LIMIT 5", (c["id"],)):
            out.append(f"Deal #{d['id']} [{d['stage']}] {d['title']} {money(d['cents'])}")
        for i in self.db.query("SELECT * FROM interactions WHERE contact_id=? ORDER BY ts DESC LIMIT 5", (c["id"],)):
            out.append(f"{time.strftime('%b %d', time.localtime(i['ts']))} {i['kind']}: {i['note']}")
        inv = [r for r in self.overdue_invoices() if r["client"].lower() == c["name"].lower()]
        if inv:
            out.append("OVERDUE invoice: " + ", ".join(f"{r['number']} {money(r['cents'])}" for r in inv))
        return "\n".join(out)

    # ------------------------------------------------------------------ spoken summaries
    def business_line(self) -> tuple[str, str]:
        """(spoken, shown) for the morning briefing. Both empty when there is no business data at all."""
        n_deals = self.db.one("SELECT count(*) AS n FROM deals WHERE stage IN ('lead','contacted','quoted','negotiating')")["n"]
        f = self.followups()
        inv = self.overdue_invoices()
        if not (n_deals or f or inv):
            return "", ""
        said, shown = [], []
        if n_deals:
            v = self.db.one("SELECT coalesce(sum(cents),0) AS v FROM deals WHERE stage IN ('lead','contacted','quoted','negotiating')")["v"]
            said.append(f"You have {n_deals} open deal{'s' if n_deals != 1 else ''} worth {money(v)}.")
            shown.append(self.pipeline())
        if inv:
            said.append(f"{len(inv)} invoice{'s are' if len(inv) != 1 else ' is'} overdue, including {inv[0]['client']}.")
            shown.append("Overdue invoices: " + ", ".join(f"{r['number']} {r['client']} {money(r['cents'])}" for r in inv[:5]))
        if f:
            names = ", ".join(x["name"] for x in f[:3])
            said.append(f"Worth a follow-up today: {names}.")
            shown.append("Follow up with:\n" + "\n".join(f"  - {x['name']}: {x['why']}" for x in f))
        return " ".join(said), "\n".join(shown)

    def week_line(self) -> tuple[str, str]:
        since = self.now() - 7 * DAY
        won = self.db.one("SELECT count(*) AS n, coalesce(sum(cents),0) AS v FROM deals WHERE stage='won' AND closed>=?", (since,))
        lost = self.db.one("SELECT count(*) AS n FROM deals WHERE stage='lost' AND closed>=?", (since,))
        new = self.db.one("SELECT count(*) AS n FROM deals WHERE created>=?", (since,))
        touches = self.db.one("SELECT count(*) AS n FROM interactions WHERE ts>=? AND kind!='note'", (since,))
        if not (new["n"] or won["n"] or lost["n"] or touches["n"]):
            return "", ""
        said = (f"This week you added {new['n']} deal{'s' if new['n'] != 1 else ''}, won {won['n']} ({money(won['v'])}), lost {lost['n']}, "
                f"and made {touches['n']} contact{'s' if touches['n'] != 1 else ''}.")
        return said, said
