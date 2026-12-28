"""Your lists - to-do, shopping, packing, anything you name ("add milk and eggs to my shopping list", "what's on my to do
list", "cross off milk"). Kept in Pakman's database on this PC; items only come from your own words (a model-written plan
can't add to them - see director.USER_WORDS_TOOLS). Every change is read back from the database before it's reported."""
from __future__ import annotations

import re
import time

ALIASES = {"todo": "to-do", "to do": "to-do", "to-do": "to-do", "todos": "to-do", "tasks": "to-do", "task": "to-do",
           "shopping": "shopping", "grocery": "shopping", "groceries": "shopping", "grocery shopping": "shopping"}


def list_name(name: str) -> str:
    n = re.sub(r"\s+", " ", str(name or "").strip().lower()).removeprefix("my ").removeprefix("the ")
    n = re.sub(r"\s*list$", "", n).strip()
    if not n:
        return "to-do"
    if len(n) > 40 or not re.fullmatch(r"[\w' -]+", n):
        raise ValueError("give the list a short name, like 'shopping' or 'packing'")
    return ALIASES.get(n, n)


def split_items(text: str) -> list[str]:
    """'milk, eggs and bread' -> ['milk', 'eggs', 'bread'] (a single item with 'and' inside a name stays whole only when
    quoted)."""
    t = str(text or "").strip()
    if not t:
        return []
    if (t[0], t[-1]) in (('"', '"'), ("'", "'")):
        return [t[1:-1].strip()] if t[1:-1].strip() else []
    parts = re.split(r"\s*(?:,|;|\n|\band also\b|\band\b|&)\s*", t)
    return [p.strip(" .") for p in parts if p.strip(" .")][:50]


def _nice(iso: str) -> str:
    import datetime as _dt
    d = _dt.date.fromisoformat(iso)
    t = _dt.date.today()
    if d == t:
        return "today"
    if d == t + _dt.timedelta(days=1):
        return "tomorrow"
    return d.strftime("%a %b %d").replace(" 0", " ")


class Lists:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS list_items(id INTEGER PRIMARY KEY, list TEXT, item TEXT, done INTEGER DEFAULT 0, "
                  "created REAL, done_at REAL); CREATE INDEX IF NOT EXISTS list_items_list ON list_items(list);")
        cols = {r["name"] for r in db.query("PRAGMA table_info(list_items)")}
        if "due" not in cols:                                   # older databases: add the due date column
            db.script("ALTER TABLE list_items ADD COLUMN due TEXT;")

    def _items(self, name: str, include_done: bool = True) -> list[dict]:
        rows = self.db.query("SELECT * FROM list_items WHERE list=? ORDER BY done, due IS NULL, due, id", (name,))
        return [dict(r) for r in rows if include_done or not r["done"]]

    def add(self, name: str, items, due: str = "") -> str:
        ln = list_name(name)
        due_iso = ""
        if str(due or "").strip():
            import datetime as _dt
            from .datecalc import parse_day
            d, _how = parse_day(str(due), _dt.date.today())
            due_iso = d.isoformat()
        new = split_items(items) if isinstance(items, str) else [str(i).strip() for i in items or [] if str(i).strip()]
        if not new:
            raise ValueError("say what to add")
        have = {r["item"].lower() for r in self._items(ln, include_done=False)}
        added, already = [], []
        for it in new:
            if it.lower() in have:
                already.append(it)
                continue
            self.db.run("INSERT INTO list_items(list, item, created, due) VALUES(?,?,?,?)", (ln, it[:200], time.time(), due_iso or None))
            have.add(it.lower())
            added.append(it)
        now_have = {r["item"].lower() for r in self._items(ln, include_done=False)}
        missing = [a for a in added if a.lower() not in now_have]
        if missing:
            raise RuntimeError(f"couldn't save {', '.join(missing)} to your {ln} list")
        out = (f"Added {', '.join(added)} to your {ln} list" + (f", due {_nice(due_iso)}" if due_iso and added else "") if added
               else f"Nothing new for your {ln} list")
        if already:
            out += f" ({', '.join(already)} {'was' if len(already) == 1 else 'were'} already on it)"
        return out + f". It has {len(now_have)} item{'s' if len(now_have) != 1 else ''} to do."

    def show(self, name: str = "to-do") -> str:
        ln = list_name(name)
        items = self._items(ln)
        if not items:
            return f"Your {ln} list is empty." + self._others(ln)
        todo = [r["item"] for r in items if not r["done"]]
        done = [r["item"] for r in items if r["done"]]
        todo_rows = [r for r in items if not r["done"]]
        out = [f"Your {ln} list ({len(todo)} to do):"] + [f"  - {r['item']}" + (f" (due {_nice(r['due'])})" if r.get("due") else "") for r in todo_rows]
        if done:
            out.append(f"  Done: {', '.join(done[-8:])}")
        return "\n".join(out)

    def _others(self, ln: str) -> str:
        names = [r["list"] for r in self.db.query("SELECT DISTINCT list FROM list_items WHERE done=0") if r["list"] != ln]
        return f" You also have: {', '.join(names)}." if names else ""

    def due(self, within_days: int = 0) -> str:
        """What's due today (or within N days), across every list - overdue first."""
        import datetime as _dt
        today = _dt.date.today()
        end = today + _dt.timedelta(days=max(0, int(within_days)))
        rows = [dict(r) for r in self.db.query("SELECT * FROM list_items WHERE done=0 AND due IS NOT NULL ORDER BY due, id")]
        rows = [r for r in rows if _dt.date.fromisoformat(r["due"]) <= end]
        if not rows:
            return "Nothing on your lists is due " + ("today." if not within_days else f"in the next {within_days} days.")
        lines = [("Due today" if not within_days else f"Due in the next {within_days} days") + ":"]
        for r in rows:
            d = _dt.date.fromisoformat(r["due"])
            tag = "OVERDUE " if d < today else ""
            lines.append(f"  - {tag}{r['item']} ({r['list']}, {_nice(r['due'])})")
        return "\n".join(lines)

    def all(self) -> str:
        rows = self.db.query("SELECT list, SUM(done=0) AS todo, COUNT(*) AS n FROM list_items GROUP BY list ORDER BY list")
        if not rows:
            return "You have no lists yet. Say 'add milk to my shopping list' to start one."
        return "Your lists: " + ", ".join(f"{r['list']} ({r['todo']} to do)" for r in rows) + "."

    def _match(self, ln: str, item: str, done=None) -> list[dict]:
        want = str(item or "").strip().lower().strip(" .")
        rows = [r for r in self._items(ln) if done is None or bool(r["done"]) == done]
        exact = [r for r in rows if r["item"].lower() == want]
        return exact or [r for r in rows if want and want in r["item"].lower()]

    def done(self, name: str, item: str) -> str:
        ln = list_name(name)
        hits = self._match(ln, item, done=False)
        if not hits:
            return f"'{item}' isn't on your {ln} list."
        if len(hits) > 1:
            return f"More than one item matches '{item}': {', '.join(r['item'] for r in hits)}. Say which."
        self.db.run("UPDATE list_items SET done=1, done_at=? WHERE id=?", (time.time(), hits[0]["id"]))
        if not self.db.query("SELECT done FROM list_items WHERE id=?", (hits[0]["id"],))[0]["done"]:
            raise RuntimeError("couldn't mark it done")
        left = len(self._items(ln, include_done=False))
        return f"Crossed off {hits[0]['item']}. {left} left on your {ln} list."

    def remove(self, name: str, item: str) -> str:
        ln = list_name(name)
        hits = self._match(ln, item)
        if not hits:
            return f"'{item}' isn't on your {ln} list."
        if len(hits) > 1:
            return f"More than one item matches '{item}': {', '.join(r['item'] for r in hits)}. Say which."
        self.db.run("DELETE FROM list_items WHERE id=?", (hits[0]["id"],))
        return f"Removed {hits[0]['item']} from your {ln} list."

    def clear(self, name: str, done_only: bool = False) -> str:
        ln = list_name(name)
        n = len([r for r in self._items(ln) if r["done"] or not done_only])
        self.db.run("DELETE FROM list_items WHERE list=?" + (" AND done=1" if done_only else ""), (ln,))
        return f"Cleared {n} item{'s' if n != 1 else ''} from your {ln} list" + (" (the crossed-off ones)" if done_only else "") + "."

    def view(self) -> list[dict]:
        """Every list with its items, for the Home page."""
        out: dict[str, list] = {}
        for r in self.db.query("SELECT * FROM list_items ORDER BY list, done, id"):
            out.setdefault(r["list"], []).append({"id": r["id"], "item": r["item"], "done": bool(r["done"]),
                                                  "due": _nice(r["due"]) if r["due"] else ""})
        return [{"name": k, "items": v} for k, v in out.items()]

    def set_done(self, item_id: int, done: bool) -> bool:
        self.db.run("UPDATE list_items SET done=?, done_at=? WHERE id=?", (1 if done else 0, time.time() if done else None, int(item_id)))
        rows = self.db.query("SELECT done FROM list_items WHERE id=?", (int(item_id),))
        return bool(rows) and bool(rows[0]["done"]) == bool(done)

    def delete_id(self, item_id: int) -> bool:
        self.db.run("DELETE FROM list_items WHERE id=?", (int(item_id),))
        return not self.db.query("SELECT id FROM list_items WHERE id=?", (int(item_id),))
