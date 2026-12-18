"""Nudge manager: decides WHEN a proactive suggestion is worth interrupting you for, and learns which kinds you ignore.

Rules, in plain words:
  * every kind of nudge has a cooldown (default once a day; "stuck on an error" 45 min; "take a break" 90 min)
  * each time you ignore one, its cooldown doubles; after `nudges.mute_after` (4) ignores in a row it goes quiet for 14 days
  * acting on one (or saying "thanks") resets it; "stop reminding me about that" mutes it until you ask for it back
  * a daily cap (`proactive.max_per_day`) that survives a restart, quiet hours, and no nudges while you're in a focus session
"Ignored" means: it was delivered, you were at the keyboard, and 10 minutes passed with no reaction. If you were away it doesn't count against it."""
from __future__ import annotations

import time

BASE_COOLDOWN = {                    # seconds between two nudges of the same kind
    "stuck": 45 * 60, "break": 90 * 60, "meal": 5 * 3600, "water": 3 * 3600,
    "disk": 24 * 3600, "mem": 6 * 3600, "battery": 30 * 60, "backup": 24 * 3600, "export": 24 * 3600,
}
DEFAULT_COOLDOWN = 24 * 3600
URGENT = {"battery", "alerts", "disk"}                  # still allowed during focus/quiet hours (notification only)
GRACE = 600                                              # seconds to react before it counts as ignored
MUTE_DAYS = 14


WHY = {   # nudge kind -> the rule that fired it (blueprint 569: always able to say why Pakman spoke up)
    "disk": "your system drive was more than 90% full, or it's filling fast enough to run out within a month",
    "mem": "memory use was above 92%",
    "battery": "the battery was low and not charging",
    "uptime": "the PC hadn't restarted in over 14 days (pending updates only finish after a restart)",
    "backup": "my last backup of myself was more than a week old",
    "export": "you have a lot of memories and no full backup in 3 weeks",
    "alerts": "3 or more security alerts were waiting for review",
    "stuck": "the same error stayed on your screen for 10+ minutes (screen history is on)",
    "break": "presence sensing saw you at the computer for a long stretch without a break",
    "meal": "you'd been at the computer a long time and it was around a mealtime",
    "health_disk": "the disk-space trend predicts it will fill up soon",
    "health_leak": "a program's memory kept growing for hours and never shrank (looks like a leak)",
    "health_battery": "the battery holds much less charge than when new",
    "health_temp": "the average temperature this week is noticeably higher than last week",
    "renewal": "a charge that repeats every month/year in your transactions is due again within a few days",
}


class Nudges:
    def __init__(self, db, cfg, now=time.time):
        self.db, self.cfg, self.now = db, cfg, now
        db.script("""CREATE TABLE IF NOT EXISTS nudge_state(key TEXT PRIMARY KEY, ignores INTEGER DEFAULT 0, last_sent REAL DEFAULT 0, muted_until REAL DEFAULT 0, sent INTEGER DEFAULT 0, helped INTEGER DEFAULT 0);
                     CREATE TABLE IF NOT EXISTS nudge_log(id INTEGER PRIMARY KEY, ts REAL, key TEXT, outcome TEXT, settled REAL);""")

    def _st(self, key: str) -> dict:
        r = self.db.one("SELECT * FROM nudge_state WHERE key=?", (key,))
        return dict(r) if r else {"key": key, "ignores": 0, "last_sent": 0.0, "muted_until": 0.0, "sent": 0, "helped": 0}

    def _put(self, st: dict) -> None:
        self.db.run("INSERT INTO nudge_state(key,ignores,last_sent,muted_until,sent,helped) VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET ignores=?, last_sent=?, muted_until=?, sent=?, helped=?",
                    (st["key"], st["ignores"], st["last_sent"], st["muted_until"], st["sent"], st["helped"], st["ignores"], st["last_sent"], st["muted_until"], st["sent"], st["helped"]))

    def cooldown(self, key: str, ignores: int | None = None) -> float:
        st_ign = self._st(key)["ignores"] if ignores is None else ignores
        base = float(self.cfg.get(f"nudges.cooldown.{key}", BASE_COOLDOWN.get(key.split(":")[0], DEFAULT_COOLDOWN)))
        return base * (2 ** min(st_ign, 5))

    def sent_today(self) -> int:
        start = time.mktime(time.struct_time((*time.localtime(self.now())[:3], 0, 0, 0, 0, 0, -1)))
        return self.db.one("SELECT COUNT(*) AS n FROM nudge_log WHERE ts>=?", (start,))["n"]

    def allowed(self, key: str, urgent: bool = False, quiet: bool = False, focus: bool = False) -> tuple[bool, str]:
        st = self._st(key)
        now = self.now()
        if st["muted_until"] > now:
            return False, "muted"
        if st["last_sent"] and now - st["last_sent"] < self.cooldown(key, st["ignores"]):
            return False, "cooldown"
        if self.sent_today() >= int(self.cfg.get("proactive.max_per_day", 6)):
            return False, "daily cap"
        base = key.split(":")[0]
        if (quiet or focus) and not (urgent or base in URGENT):
            return False, "quiet hours" if quiet else "focus session"
        return True, ""

    def sent(self, key: str) -> int:
        st = self._st(key)
        st["last_sent"], st["sent"] = self.now(), st["sent"] + 1
        self._put(st)
        return self.db.run("INSERT INTO nudge_log(ts,key,outcome) VALUES(?,?,NULL)", (self.now(), key))

    def settle(self, active: bool = True) -> list[str]:
        """Close out nudges nobody reacted to. Call every few minutes. If you were away, it doesn't count against the kind."""
        out = []
        rows = self.db.query("SELECT id,key,ts FROM nudge_log WHERE outcome IS NULL AND ts<?", (self.now() - GRACE,))
        for r in rows:
            if not active:
                self.db.run("UPDATE nudge_log SET outcome='away', settled=? WHERE id=?", (self.now(), r["id"]))
                continue
            st = self._st(r["key"])
            st["ignores"] += 1
            if st["ignores"] >= int(self.cfg.get("nudges.mute_after", 4)):
                st["muted_until"] = self.now() + MUTE_DAYS * 86400
                out.append(r["key"])
            self._put(st)
            self.db.run("UPDATE nudge_log SET outcome='ignored', settled=? WHERE id=?", (self.now(), r["id"]))
        return out

    def responded(self, key: str = "", kind: str = "helpful") -> str:
        """kind: helpful | acted | snooze | mute. With no key it applies to the most recent unresolved (or latest) nudge."""
        if not key:
            r = self.db.one("SELECT key FROM nudge_log ORDER BY id DESC LIMIT 1")
            if not r:
                return "I haven't nudged you about anything yet."
            key = r["key"]
        st = self._st(key)
        if kind in ("helpful", "acted"):
            st["ignores"], st["helped"] = 0, st["helped"] + 1
            msg = f"Good - I'll keep telling you about '{key}' when it matters."
        elif kind == "snooze":
            st["last_sent"] = self.now() + 2 * 3600 - self.cooldown(key, st["ignores"])
            msg = f"OK, no more '{key}' reminders for a couple of hours."
        else:
            st["muted_until"] = self.now() + MUTE_DAYS * 86400
            msg = f"OK, I won't bring up '{key}' for {MUTE_DAYS} days. Say 'turn {key} reminders back on' any time."
        self._put(st)
        self.db.run("UPDATE nudge_log SET outcome=?, settled=? WHERE id=(SELECT MAX(id) FROM nudge_log WHERE key=? AND outcome IS NULL)", (kind, self.now(), key))
        return msg

    def why(self, last_text: str = "") -> str:
        """'Why did you tell me that?' - the most recent nudge, the rule behind it, when it can come back and how to stop it."""
        r = self.db.one("SELECT key, ts FROM nudge_log ORDER BY id DESC LIMIT 1")
        if not r:
            return "I haven't brought anything up on my own yet."
        key, base = r["key"], r["key"].split(":")[0].split("_leak")[0]
        reason = WHY.get(key) or WHY.get(base) or WHY.get(key.split(":")[0]) or "one of my routine checks noticed it"
        hrs = self.cooldown(key) / 3600
        said = f"I said \"{last_text[:160]}\" " if last_text else "I spoke up "
        when = time.strftime("%H:%M", time.localtime(r["ts"]))
        return (f"{said}at {when} because {reason}. It won't repeat for at least {hrs:.0f} hour(s). "
                f"Say 'stop reminding me about that' to mute it, or turn all suggestions off with proactive.enabled = false.")

    def unmute(self, key: str = "") -> str:
        if key:
            rows = self.db.query("SELECT key FROM nudge_state WHERE key=? OR key LIKE ?", (key, key + ":%"))
        else:
            rows = self.db.query("SELECT key FROM nudge_state WHERE muted_until>?", (self.now(),))
        for r in rows:
            st = self._st(r["key"])
            st["muted_until"], st["ignores"] = 0.0, 0
            self._put(st)
        return f"Turned {len(rows)} kind(s) of reminder back on." if rows else "Nothing was muted."

    def match_key(self, word: str) -> str:
        """'water', 'breaks', 'the backup one' -> a known key."""
        w = (word or "").lower().strip()
        keys = [r["key"] for r in self.db.query("SELECT key FROM nudge_state")] + list(BASE_COOLDOWN)
        for k in dict.fromkeys(keys):
            kb = k.split(":")[0]
            if kb == w or kb.rstrip("s") == w.rstrip("s") or (len(w) > 3 and (w in k or k in w)):
                return k
        return ""

    def status(self) -> str:
        rows = self.db.query("SELECT * FROM nudge_state WHERE sent>0 ORDER BY sent DESC")
        if not rows:
            return "I haven't nudged you about anything yet."
        out = []
        now = self.now()
        for r in rows[:10]:
            tag = "MUTED" if r["muted_until"] > now else (f"ignored {r['ignores']}x in a row, waits {self.cooldown(r['key'], r['ignores']) / 3600:.0f}h" if r["ignores"] else "ok")
            out.append(f"{r['key']}: sent {r['sent']}, helped {r['helped']}, {tag}")
        return "\n".join(out)
