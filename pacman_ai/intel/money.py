"""Money: a private ledger, budgets, bank-CSV import, subscription finder, invoices and an opportunity scanner.
Amounts are stored as integer cents (no float rounding). Everything stays in your local database.
Honest limits: Pakman does bookkeeping and finds leads; it cannot promise income, and it never moves money."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from ..paths import expand as _expand

RULES = [  # (category, keywords) - first match wins; edit with money.rule in a future release or just set category yourself
    ("groceries", ("grocery", "supermarket", "kroger", "walmart", "aldi", "safeway", "trader joe", "whole foods", "publix", "costco")),
    ("dining", ("restaurant", "mcdonald", "starbucks", "cafe", "pizza", "doordash", "ubereats", "grubhub", "chipotle", "burger")),
    ("transport", ("uber", "lyft", "shell", "exxon", "chevron", "gas station", "metro", "parking", "fuel")),
    ("subscriptions", ("netflix", "spotify", "hulu", "disney", "youtube", "prime", "patreon", "icloud", "github", "openai", "adobe")),
    ("utilities", ("electric", "water bill", "internet", "comcast", "verizon", "t-mobile", "at&t", "utility", "phone")),
    ("shopping", ("amazon", "ebay", "target", "best buy", "newegg", "etsy", "aliexpress", "store")),
    ("rent", ("rent", "landlord", "mortgage")),
    ("income", ("payroll", "salary", "deposit", "paycheck", "direct dep", "venmo cashout", "invoice")),
]


def to_cents(v) -> int:
    s = str(v).strip()
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.endswith("-")
    s = re.sub(r"[^\d.,]", "", s)
    if s.count(",") and s.count("."):
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif s.count(",") == 1 and len(s.split(",")[1]) <= 2:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        c = int((Decimal(s) * 100).to_integral_value())
    except (InvalidOperation, ValueError):
        raise ValueError(f"'{v}' is not an amount")
    return -c if neg else c


def money(c: int) -> str:
    return f"{'-' if c < 0 else ''}${abs(c) // 100:,}.{abs(c) % 100:02d}"


def parse_date(s: str) -> str:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d.%m.%Y", "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d", "%m-%d-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"can't read the date '{s}' (use YYYY-MM-DD)")


def by_date(s: str, today: date | None = None) -> str:
    """A target date: '2027-06-01', 'June 1, 2027', 'june', 'june 2027', 'end of june' -> YYYY-MM-DD (a bare month = its last
    day, the next time it comes round)."""
    import calendar
    import re as _re
    try:
        return parse_date(s)
    except ValueError:
        pass
    today = today or date.today()
    m = _re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:\s+(\d{4}))?", str(s or "").lower())
    if not m:
        raise ValueError(f"can't read the date '{s}' (say e.g. 'June 2027' or 2027-06-30)")
    month = ("jan feb mar apr may jun jul aug sep oct nov dec".split()).index(m.group(1)) + 1
    year = int(m.group(2)) if m.group(2) else (today.year if month >= today.month else today.year + 1)
    return date(year, month, calendar.monthrange(year, month)[1]).isoformat()


def categorize(desc: str) -> str:
    low = desc.lower()
    for cat, words in RULES:
        if any(w in low for w in words):
            return cat
    return "other"


def month_key(m: str | None) -> str:
    if not m or m.lower() in ("this", "now", "current", "this month"):
        return time.strftime("%Y-%m")
    if m.lower() in ("last", "last month", "previous"):
        y, mo = map(int, time.strftime("%Y-%m").split("-"))
        mo -= 1
        if mo == 0:
            y, mo = y - 1, 12
        return f"{y}-{mo:02d}"
    if re.fullmatch(r"\d{4}-\d{2}", m):
        return m
    raise ValueError("month should look like 2026-10 (or 'this' / 'last')")


class Money:
    def __init__(self, db):
        self.db = db
        db.script("""
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, day TEXT, cents INTEGER, descr TEXT, category TEXT, source TEXT, uid TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS budgets(category TEXT PRIMARY KEY, cents INTEGER);
CREATE TABLE IF NOT EXISTS savings_goals(name TEXT PRIMARY KEY, target INTEGER, saved INTEGER DEFAULT 0, by TEXT DEFAULT '', created REAL);
CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY, number TEXT UNIQUE, client TEXT, cents INTEGER, descr TEXT, issued TEXT, due TEXT, paid INTEGER DEFAULT 0, path TEXT);
CREATE TABLE IF NOT EXISTS opportunities(id INTEGER PRIMARY KEY, title TEXT, url TEXT UNIQUE, snippet TEXT, score INTEGER, found REAL, status TEXT DEFAULT 'new');
CREATE INDEX IF NOT EXISTS ledger_day ON ledger(day);""")

    # ------------------------------------------------------------------ ledger
    def add(self, amount, desc: str, category: str = "", day: str = "", income: bool = False, source: str = "manual") -> str:
        c = to_cents(amount)
        c = abs(c) if income else (-abs(c) if source == "manual" and c > 0 else c)   # manual entries: a plain number is an expense
        d = parse_date(day) if day else time.strftime("%Y-%m-%d")
        cat = category.strip().lower() or ("income" if c > 0 else categorize(desc))
        uid = hashlib.sha1(f"{d}|{c}|{desc}|{time.time() if source == 'manual' else ''}".encode()).hexdigest()
        self.db.run("INSERT OR IGNORE INTO ledger(day,cents,descr,category,source,uid) VALUES(?,?,?,?,?,?)", (d, c, desc[:200], cat, source, uid))
        return f"{'income' if c > 0 else 'expense'} {money(abs(c))} on {d} ({cat}): {desc}"

    def import_csv(self, path: str) -> str:
        p = Path(_expand(path))
        text = p.read_text(encoding="utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(text.splitlines(), dialect))
        hi = next((i for i, r in enumerate(rows[:15]) if any(re.search(r"date", c, re.I) for c in r)), None)
        if hi is None:
            raise ValueError("couldn't find a header row with a Date column - is this a bank export?")
        head = [c.strip().lower() for c in rows[hi]]

        def col(*names):
            for n in names:
                for i, h in enumerate(head):
                    if n in h:
                        return i
            return None
        di, desci = col("date"), col("description", "memo", "payee", "details", "name", "narrative")
        ai, debi, crei = col("amount"), col("debit", "withdraw", "paid out"), col("credit", "deposit", "paid in")
        if di is None or desci is None or (ai is None and debi is None and crei is None):
            raise ValueError(f"need Date, Description and Amount (or Debit/Credit) columns; found: {', '.join(head)}")
        added = skipped = bad = 0
        for r in rows[hi + 1:]:
            if len(r) <= max(x for x in (di, desci, ai, debi, crei) if x is not None):
                continue
            try:
                day = parse_date(r[di])
                if ai is not None and r[ai].strip():
                    c = to_cents(r[ai])
                else:
                    cr = to_cents(r[crei]) if crei is not None and r[crei].strip() else 0
                    de = to_cents(r[debi]) if debi is not None and r[debi].strip() else 0
                    c = abs(cr) - abs(de)
            except ValueError:
                bad += 1
                continue
            desc = r[desci].strip()[:200]
            uid = hashlib.sha1(f"{day}|{c}|{desc}".encode()).hexdigest()
            n = self.db.changed("INSERT OR IGNORE INTO ledger(day,cents,descr,category,source,uid) VALUES(?,?,?,?,?,?)",
                            (day, c, desc, "income" if c > 0 else categorize(desc), "import", uid))
            added += 1 if n else 0
            skipped += 0 if n else 1
        return f"Imported {added} transactions ({skipped} already there, {bad} unreadable)."

    def month(self, m: str | None = None) -> list[dict]:
        return self.db.query("SELECT * FROM ledger WHERE substr(day,1,7)=? ORDER BY day", (month_key(m),))

    def spent(self, m: str | None = None, category: str | None = None) -> int:
        q, a = "SELECT COALESCE(SUM(-cents),0) AS s FROM ledger WHERE cents<0 AND substr(day,1,7)=?", [month_key(m)]
        if category:
            q += " AND category=?"
            a.append(category)
        return int(self.db.one(q, a)["s"])

    def set_budget(self, category: str, amount) -> str:
        self.db.run("INSERT INTO budgets(category,cents) VALUES(?,?) ON CONFLICT(category) DO UPDATE SET cents=?", (category.lower(), abs(to_cents(amount)), abs(to_cents(amount))))
        return f"budget for {category.lower()}: {money(abs(to_cents(amount)))} per month"

    def report(self, m: str | None = None) -> str:
        key = month_key(m)
        rows = self.month(key)
        if not rows:
            return f"No transactions recorded for {key}. Add some (money.add) or import your bank's CSV (money.import)."
        inc = sum(r["cents"] for r in rows if r["cents"] > 0)
        out = -sum(r["cents"] for r in rows if r["cents"] < 0)
        by: dict[str, int] = {}
        for r in rows:
            if r["cents"] < 0:
                by[r["category"]] = by.get(r["category"], 0) - r["cents"]
        budgets = {b["category"]: b["cents"] for b in self.db.query("SELECT * FROM budgets")}
        lines = [f"{key}:  income {money(inc)}   spent {money(out)}   net {money(inc - out)}"]
        for cat, v in sorted(by.items(), key=lambda x: -x[1]):
            b = budgets.get(cat)
            flag = "" if b is None else (f"  / {money(b)}  OVER by {money(v - b)}" if v > b else f"  / {money(b)}  ({int(v * 100 / b) if b else 0}%)")
            lines.append(f"  {cat:14} {money(v):>12}{flag}")
        for cat, b in budgets.items():
            if cat not in by:
                lines.append(f"  {cat:14} {money(0):>12}  / {money(b)}  (0%)")
        return "\n".join(lines)

    def recurring(self) -> list[dict]:
        """Charges that repeat about monthly or yearly with a steady amount: name, amount (cents), period, last and NEXT date."""
        from datetime import timedelta
        rows = self.db.query("SELECT day,cents,descr FROM ledger WHERE cents<0 ORDER BY day")
        groups: dict[str, list] = {}
        for r in rows:
            key = re.sub(r"[^a-z]+", " ", r["descr"].lower()).strip()[:24]
            if key:
                groups.setdefault(key, []).append(r)
        found = []
        for key, g in groups.items():
            if len(g) < 2:
                continue
            days = [datetime.strptime(x["day"], "%Y-%m-%d").date() for x in g]
            gaps = [(b - a).days for a, b in zip(days, days[1:])]
            amts = [-x["cents"] for x in g]
            if gaps and all(25 <= gp <= 35 or 360 <= gp <= 370 for gp in gaps) and max(amts) <= min(amts) * 1.1:
                yearly = all(gp >= 360 for gp in gaps)
                step = sorted(gaps)[len(gaps) // 2]
                found.append({"name": key, "amount": amts[-1], "period": "yearly" if yearly else "monthly",
                              "last": days[-1], "next": days[-1] + timedelta(days=step)})
        return found

    def renewals_soon(self, days: int = 3, today: date | None = None) -> list[dict]:
        today = today or date.today()
        return [r for r in self.recurring() if 0 <= (r["next"] - today).days <= days]

    def subscriptions(self) -> str:
        found = self.recurring()
        if not found:
            return "No recurring charges detected yet (needs at least two similar charges about a month apart)."
        tot = sum(r["amount"] if r["period"] == "monthly" else r["amount"] / 12 for r in found)
        return ("Recurring charges (next charge is estimated from the past ones):\n"
                + "\n".join(f"  {r['name']:26} {money(r['amount']):>10} {r['period']:8} next ~{r['next'].strftime('%b %d')}" for r in found)
                + f"\nAbout {money(int(tot))}/month, {money(int(tot * 12))}/year. Cancel what you don't use.")

    # ------------------------------------------------------------------ invoices
    def invoice_create(self, client: str, amount, descr: str, folder: str, due_days: int = 14, you: str = "") -> str:
        from ..computer import docwriter
        c = abs(to_cents(amount))
        n = (self.db.one("SELECT COUNT(*) n FROM invoices")["n"] or 0) + 1
        number = f"INV-{time.strftime('%Y')}-{n:03d}"
        issued, due = date.today(), date.fromordinal(date.today().toordinal() + int(due_days))
        body = (f"Invoice {number}\n\nFrom: {you or '(your name)'}\nTo: {client}\nIssued: {issued}\nDue: {due}\n\n## Services\n- {descr}\n\n"
                f"**Total due: {money(c)}**\n\nThank you for your business.")
        path = Path(folder) / f"{number}.docx"
        docwriter.create(str(path), body, "INVOICE")
        self.db.run("INSERT INTO invoices(number,client,cents,descr,issued,due,path) VALUES(?,?,?,?,?,?,?)", (number, client, c, descr[:200], str(issued), str(due), str(path)))
        return f"Created {number} for {client}: {money(c)}, due {due}. File: {path}"

    def invoice_paid(self, number: str) -> str:
        r = self.db.one("SELECT * FROM invoices WHERE number=? COLLATE NOCASE", (number.strip(),))
        if not r:
            raise ValueError("no such invoice: " + number)
        if r["paid"]:
            return f"{r['number']} was already marked paid."
        self.db.run("UPDATE invoices SET paid=1 WHERE id=?", (r["id"],))
        self.add(r["cents"] / 100, f"Invoice {r['number']} from {r['client']}", "income", income=True, source="invoice")
        return f"{r['number']} marked paid; {money(r['cents'])} added to income."

    def invoices(self) -> str:
        rows = self.db.query("SELECT * FROM invoices ORDER BY id DESC")
        today = time.strftime("%Y-%m-%d")
        return "\n".join(f"{r['number']}  {r['client']:20} {money(r['cents']):>10}  " + ("PAID" if r["paid"] else ("OVERDUE" if r["due"] < today else "due " + r["due"])) for r in rows) or "No invoices yet."

    # ------------------------------------------------------------------ opportunities
    def add_opportunities(self, hits: list[dict], skills: list[str]) -> int:
        n = 0
        words = [s.lower() for s in skills if s.strip()]
        for h in hits:
            url = h.get("url", "")
            if not url.startswith(("http://", "https://")):
                continue
            text = (h.get("title", "") + " " + h.get("snippet", "")).lower()
            score = sum(2 for w in words if w in text) + sum(1 for w in ("remote", "freelance", "contract", "paid", "bounty", "gig") if w in text)
            n += 1 if self.db.changed("INSERT OR IGNORE INTO opportunities(title,url,snippet,score,found) VALUES(?,?,?,?,?)",
                                  (h.get("title", "")[:150], url, h.get("snippet", "")[:300], score, time.time())) else 0
        return n

    def opportunities(self, status: str = "new", limit: int = 10) -> str:
        rows = self.db.query("SELECT * FROM opportunities WHERE status=? ORDER BY score DESC, found DESC LIMIT ?", (status, int(limit)))
        return "\n".join(f"[{r['id']}] ({r['score']}) {r['title']}\n     {r['url']}\n     {r['snippet'][:140]}" for r in rows) + \
            "\nThese are leads from the open web - verify any client or payer yourself before sending work or personal details." if rows else "No saved leads. Run opportunity.scan."

    def mark_opportunity(self, oid: int, status: str) -> str:
        return "updated" if self.db.run("UPDATE opportunities SET status=? WHERE id=?", (status, int(oid))) else "no such lead"


    # ---- savings goals (blueprint 500): tracking only - Pakman never moves money
    def goal_set(self, name: str, target, by: str = "", saved=0) -> str:
        import time as _t
        n = str(name or "").strip().lower()[:60]
        if not n:
            raise ValueError("name the goal, e.g. 'new laptop'")
        t = to_cents(target)
        if t <= 0:
            raise ValueError("the target must be more than zero")
        day = by_date(by) if str(by or "").strip() else ""
        self.db.run("INSERT INTO savings_goals(name,target,saved,by,created) VALUES (?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                    "target=excluded.target, by=excluded.by", (n, t, to_cents(saved or 0), day, _t.time()))
        return f"Savings goal '{n}': {money(t)}" + (f" by {day}" if day else "") + ". Say 'I saved 50 for my " + n + "' to add to it."

    def goal_add(self, name: str, amount) -> str:
        n = str(name or "").strip().lower()
        row = self.db.one("SELECT * FROM savings_goals WHERE name=?", (n,))
        if not row:
            names = [r["name"] for r in self.db.query("SELECT name FROM savings_goals")]
            raise LookupError(f"there's no savings goal called '{name}'" + (f" (goals: {', '.join(names)})" if names else ""))
        c = to_cents(amount)
        self.db.run("UPDATE savings_goals SET saved=MAX(0, saved+?) WHERE name=?", (c, n))
        return self.goals_report(n)

    def goals_report(self, only: str = "", today: date | None = None) -> str:
        today = today or date.today()
        rows = self.db.query("SELECT * FROM savings_goals" + (" WHERE name=?" if only else "") + " ORDER BY created", (only,) if only else ())
        if not rows:
            return "No savings goals yet. Say 'save 800 for a new laptop by June'."
        out = []
        for r in rows:
            pct = min(100, round(100 * r["saved"] / r["target"])) if r["target"] else 0
            bar = "#" * (pct // 10) + "-" * (10 - pct // 10)
            line = f"{r['name']}: {money(r['saved'])} of {money(r['target'])} [{bar}] {pct}%"
            left = r["target"] - r["saved"]
            if left <= 0:
                line += " - reached!"
            elif r["by"]:
                end = date.fromisoformat(r["by"])
                months = max(1, (end.year - today.year) * 12 + end.month - today.month + (1 if end.day >= today.day else 0))
                line += (f" - {money(left)} to go; about {money(-(-left // months))} a month until {r['by']}" if end >= today
                         else f" - {money(left)} to go; the date {r['by']} has passed")
            else:
                line += f" - {money(left)} to go"
            out.append(line)
        return "\n".join(out)


    # ---- spreadsheet export (blueprint 350): a real .xlsx, read back before it counts as done
    def export_xlsx(self, folder: str, m: str | None = None) -> str:
        from ..computer import xlsxwriter_min as X
        key = month_key(m)
        rows = self.month(m)
        tx = [["Date", "Description", "Category", "Amount"]] + [[r["day"], r["descr"], r["category"] or "", round(r["cents"] / 100, 2)] for r in rows]
        cats: dict[str, int] = {}
        for r in rows:
            if r["cents"] < 0:
                cats[r["category"] or "other"] = cats.get(r["category"] or "other", 0) - r["cents"]
        summary = [["Category", "Spent", "Budget"]] + [[c, round(v / 100, 2), round((self.db.one("SELECT cents FROM budgets WHERE category=?", (c,)) or {"cents": 0})["cents"] / 100, 2)]
                                                      for c, v in sorted(cats.items(), key=lambda x: -x[1])]
        Path(folder).mkdir(parents=True, exist_ok=True)
        path = Path(folder) / f"Money {key}.xlsx"
        X.write(str(path), {"Transactions": tx, "Summary": summary})
        back = X.verify(str(path))
        if back.get("Transactions") != [[float(v) if isinstance(v, (int, float)) else v for v in row] for row in tx]:
            raise RuntimeError("the spreadsheet didn't read back the same - it wasn't kept")
        return f"Saved {path} - {len(tx) - 1} transaction(s) and a category summary for {key}; checked by reading it back."
