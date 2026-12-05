"""Shopping assistant: wishlist, price watching with alerts, comparison, and a monthly spending limit.
HARD RULE: PacMan never clicks "Buy", never fills in card/payment details and never has your payment info. `buy` opens the product
page (after checking your monthly limit) and YOU place the order. Reasons: a web page could contain hidden instructions trying to
trick an AI into spending your money, and an order can't be undone."""
from __future__ import annotations

import html as _html
import json
import re
import time

from .money import money, to_cents


def extract_price(page: str) -> int | None:
    """Best-effort price (in cents) from a product page: JSON-LD offers, og/meta price tags, itemprop, then a $ regex."""
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(_html.unescape(m.group(1)).strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack += x
            elif isinstance(x, dict):
                for k in ("price", "lowPrice"):
                    if k in x and str(x[k]).strip():
                        try:
                            return to_cents(x[k])
                        except ValueError:
                            pass
                stack += [v for v in x.values() if isinstance(v, (dict, list))]
    for pat in (r'property=["\'](?:og:|product:)price:amount["\'][^>]*content=["\']([\d.,]+)', r'content=["\']([\d.,]+)["\'][^>]*property=["\'](?:og:|product:)price:amount',
                r'itemprop=["\']price["\'][^>]*content=["\']([\d.,]+)', r'content=["\']([\d.,]+)["\'][^>]*itemprop=["\']price'):
        m = re.search(pat, page, re.I)
        if m:
            try:
                return to_cents(m.group(1))
            except ValueError:
                pass
    vals = []
    for m in re.finditer(r"\$\s?(\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\d+(?:\.\d{2})?)", re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S | re.I)):
        try:
            vals.append(to_cents(m.group(1)))
        except ValueError:
            pass
    vals = [v for v in vals if v > 0]
    return vals[0] if vals else None


class Shopping:
    def __init__(self, db, money_, fetch, notify, limit_cents):
        self.db, self.money, self.fetch, self.notify, self.limit = db, money_, fetch, notify, limit_cents
        db.script("CREATE TABLE IF NOT EXISTS price_history(item_id INTEGER, cents INTEGER, ts REAL);")
        db.script("CREATE TABLE IF NOT EXISTS wishlist(id INTEGER PRIMARY KEY, name TEXT, url TEXT UNIQUE, target INTEGER, last INTEGER, checked REAL, alerted INTEGER);")

    def watch(self, name: str, url: str, target=None) -> str:
        if not url.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        t = abs(to_cents(target)) if target not in (None, "") else None
        self.db.run("INSERT INTO wishlist(name,url,target) VALUES(?,?,?) ON CONFLICT(url) DO UPDATE SET name=?, target=?", (name[:100], url, t, name[:100], t))
        return f"Watching '{name}'" + (f", will alert at or below {money(t)}" if t else "") + ". PacMan checks prices every 6 hours."

    def remove(self, key: str) -> str:
        n = self.db.run("DELETE FROM wishlist WHERE id=? OR name LIKE ?", (int(key) if str(key).isdigit() else -1, f"%{key}%"))
        return f"removed {n}" if n else "nothing matched"

    def list(self) -> str:
        rows = self.db.query("SELECT * FROM wishlist ORDER BY id")
        return "\n".join(f"[{r['id']}] {r['name']}: " + (money(r["last"]) if r["last"] else "price unknown") +
                         (f"  (target {money(r['target'])})" if r["target"] else "") for r in rows) or "Wishlist is empty. Add one: shop.watch"

    def check(self) -> str:
        rows = self.db.query("SELECT * FROM wishlist")
        if not rows:
            return "Wishlist is empty."
        out = []
        for r in rows:
            try:
                _f, status, _h, body = self.fetch(r["url"])
                price = extract_price(body) if status == 200 else None
            except Exception as e:  # noqa: BLE001
                out.append(f"{r['name']}: couldn't load page ({str(e)[:60]})")
                continue
            if price is None:
                out.append(f"{r['name']}: couldn't find a price on the page (some stores hide it from automated readers)")
                continue
            self.db.run("UPDATE wishlist SET last=?, checked=? WHERE id=?", (price, time.time(), r["id"]))
            self.db.run("INSERT INTO price_history(item_id,cents,ts) VALUES(?,?,?)", (r["id"], price, time.time()))
            note = ""
            if r["target"] and price <= r["target"] and r["alerted"] != price:
                self.db.run("UPDATE wishlist SET alerted=? WHERE id=?", (price, r["id"]))
                self.notify("🛒 Price drop", f"{r['name']} is now {money(price)} (target {money(r['target'])})")
                note = "  <- AT YOUR TARGET"
            elif r["last"] and price < r["last"]:
                note = f"  (down from {money(r['last'])})"
            out.append(f"{r['name']}: {money(price)}{note}")
        return "\n".join(out)

    def history(self, key: str) -> str:
        """Lowest / highest / average price seen and whether the latest one is a good deal."""
        r = self.db.one("SELECT * FROM wishlist WHERE id=? OR name LIKE ?", (int(key) if str(key).isdigit() else -1, f"%{key}%"))
        if not r:
            raise ValueError("not on your wishlist")
        rows = self.db.query("SELECT cents FROM price_history WHERE item_id=? ORDER BY ts", (r["id"],))
        if not rows:
            return f"No price checks yet for {r['name']}. Run shop.check."
        v = [x["cents"] for x in rows]
        lo, hi, avg, now = min(v), max(v), sum(v) // len(v), v[-1]
        if len(v) < 3:
            verdict = "Not enough history yet to judge (need 3+ checks over a few days)."
        elif now <= lo and lo < hi:
            verdict = "This is the LOWEST price I've seen."
        elif now <= avg * 0.95:
            verdict = "Below its usual price - a decent deal."
        elif now >= avg * 1.05:
            verdict = "Above its usual price - waiting is probably better."
        else:
            verdict = "About its usual price."
        return f"{r['name']}: now {money(now)}, low {money(lo)}, high {money(hi)}, average {money(avg)} over {len(v)} checks. {verdict}"

    def buy(self, key: str, open_page) -> str:
        """Checks the monthly limit, then opens the product page. The order itself is always placed by the human."""
        r = self.db.one("SELECT * FROM wishlist WHERE id=? OR name LIKE ?", (int(key) if str(key).isdigit() else -1, f"%{key}%"))
        if not r:
            raise ValueError("not on your wishlist - add it first with shop.watch")
        price = r["last"] or 0
        lim = self.limit()
        spent = self.money.spent(None)
        if lim and price and spent + price > lim:
            return (f"NOT opening it: {r['name']} ({money(price)}) would put this month's spending at {money(spent + price)}, over your limit of {money(lim)}. "
                    "Raise it with config shopping.monthly_limit if you really want it.")
        page = open_page(r["url"])
        left = f" That leaves {money(lim - spent - price)} of this month's limit." if lim and price else ""
        return (f"Opened {r['name']} ({money(price) if price else 'check price'}) in your browser.{left} Review it and press the buy button yourself; "
                f"PacMan never places orders or handles payment. Afterwards tell me 'I bought {r['name']}' so I log it. ({page})")

    def bought(self, key: str, amount=None) -> str:
        r = self.db.one("SELECT * FROM wishlist WHERE id=? OR name LIKE ?", (int(key) if str(key).isdigit() else -1, f"%{key}%"))
        cents = abs(to_cents(amount)) if amount not in (None, "") else (r["last"] if r else None)
        if not cents:
            raise ValueError("tell me how much it cost")
        name = r["name"] if r else str(key)
        self.money.add(cents / 100, f"Purchase: {name}", "shopping")
        if r:
            self.db.run("DELETE FROM wishlist WHERE id=?", (r["id"],))
        return f"Logged {money(cents)} for {name}" + (" and removed it from the wishlist." if r else ".")
