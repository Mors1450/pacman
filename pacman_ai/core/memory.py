"""Long-term memory: facts, preferences and lessons in SQLite with hybrid recall (full-text BM25 + meaning-based similarity),
duplicate detection, importance that grows with use and fades with age, expiry, corrections that supersede old facts, links
between related memories, and an episode log of past conversations that can be searched by similarity.

"Meaning-based" here needs no model and no download: a hashed bag of word stems and letter trigrams compared by cosine
similarity, so "I own a Ford truck" is close to "what car do I drive". If an Ollama embedding model is installed, set
`Memory.embedder` and real embeddings are blended in (and cached in the database)."""
from __future__ import annotations

import json
import math
import re
import time
from collections import Counter

STOP = set("the a an and or of to in on for with is are was were be it this that my me i you your do does did "
           "what when where who how can could would should about from at as by".split())

DUP_SIM = 0.86          # at or above: it's the same memory, merge
LINK_SIM = 0.42         # between LINK_SIM and DUP_SIM: related, link them
CORRECTION = re.compile(r"^\s*(?:actually|correction|update|no[,:]|not anymore|i (?:changed|moved|switched|no longer|don'?t .* anymore)|"
                        r"that'?s (?:wrong|not right|outdated))\b", re.I)
PREF_PATTERNS = [
    (re.compile(r"\bi (?:really )?(?:prefer|like|love|enjoy|want)\s+(.{3,90}?)(?:[.!?]|$)", re.I), "likes {}"),
    (re.compile(r"\bi (?:really )?(?:hate|dislike|can'?t stand|don'?t like)\s+(.{3,90}?)(?:[.!?]|$)", re.I), "dislikes {}"),
    (re.compile(r"\b(?:always|from now on)\s+(.{4,90}?)(?:[.!?]|$)", re.I), "wants: always {}"),
    (re.compile(r"\b(?:never|please don'?t|stop)\s+(.{4,90}?)(?:[.!?]|$)", re.I), "wants: never {}"),
    (re.compile(r"\bmy (?:favou?rite)\s+([a-z ]{3,30}?)\s+is\s+(.{2,50}?)(?:[.!?]|$)", re.I), "favourite {} is {}"),
]
SECRETISH = re.compile(r"password|passcode|api[_ -]?key|token|secret|ssn|social security|credit card|\b\d{9,}\b|[\w.+-]+@[\w-]+\.\w+", re.I)


def fts_query(q: str, limit: int = 12) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9_]{2,}", q.lower()) if w not in STOP][:limit]
    return " OR ".join(f'"{w}"' for w in words)


def _stem(w: str) -> str:
    for suf in ("ing", "edly", "ed", "es", "s", "ly"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def features(text: str) -> Counter:
    """Sparse meaning-ish vector: stems (weight 3) and letter trigrams (weight 1)."""
    f: Counter = Counter()
    for w in re.findall(r"[a-z0-9]{2,}", text.lower()):
        if w in STOP:
            continue
        st = _stem(w)
        f["w:" + st] += 3
        pad = f"^{st}$"
        for i in range(len(pad) - 2):
            f[pad[i:i + 3]] += 1
    return f


def cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def similarity(a: str, b: str) -> float:
    return cosine(features(a), features(b))


def extract_preferences(text: str) -> list[str]:
    """Conservative: only explicit 'I like / I hate / always / never / my favourite X is Y' statements, never anything that
    looks like a secret, a question, or a long ramble."""
    out = []
    if "?" in text or len(text) > 400 or SECRETISH.search(text):
        return out
    for pat, tmpl in PREF_PATTERNS:
        for m in pat.finditer(text):
            parts = [g.strip(" ,;:") for g in m.groups()]
            if any(len(p) < 3 for p in parts) or any(re.match(r"^(it|that|this|them|him|her|you|me)\b", p, re.I) for p in parts):
                continue
            out.append("User " + tmpl.format(*parts))
    return out[:3]


class Memory:
    embedder = None            # optional callable(text) -> list[float] | None (set by the app when an embedding model exists)

    def __init__(self, db):
        self.db = db
        self._feat: dict[int, tuple[str, Counter]] = {}
        db.script("""
        CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, text TEXT,
                                            tags TEXT DEFAULT '', importance INTEGER DEFAULT 1);
        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(text, tags, content='memories', content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS mem_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memories_fts(rowid, text, tags) VALUES (new.id, new.text, new.tags); END;
        CREATE TRIGGER IF NOT EXISTS mem_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, text, tags) VALUES('delete', old.id, old.text, old.tags); END;
        CREATE TRIGGER IF NOT EXISTS mem_au AFTER UPDATE OF text, tags ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, text, tags) VALUES('delete', old.id, old.text, old.tags);
            INSERT INTO memories_fts(rowid, text, tags) VALUES (new.id, new.text, new.tags); END;
        CREATE TABLE IF NOT EXISTS episodes(id INTEGER PRIMARY KEY, ts REAL, source TEXT, prompt TEXT,
                                            answer TEXT, tools TEXT, ok INTEGER);
        CREATE TABLE IF NOT EXISTS memory_links(a INTEGER, b INTEGER, PRIMARY KEY(a,b));
        CREATE TABLE IF NOT EXISTS memory_vec(id INTEGER PRIMARY KEY, vec TEXT);
        """)
        cols = {r["name"] for r in db.query("PRAGMA table_info(memories)")}
        for col, ddl in (("expires", "REAL"), ("last_used", "REAL"), ("uses", "INTEGER DEFAULT 0"), ("superseded_by", "INTEGER"),
                         ("source", "TEXT DEFAULT ''")):                 # where it came from (blueprint 276); '' = older memory
            if col not in cols:                                   # migrate databases from older versions in place
                db.run(f"ALTER TABLE memories ADD COLUMN {col} {ddl}")

    def _embed(self, text: str):
        """Embedding or None. A failing embedding service must never break remembering or recall."""
        if not self.embedder or not text.strip():
            return None
        try:
            return self.embedder(text)
        except Exception:  # noqa: BLE001
            return None

    # ---- features / similarity
    def _features(self, row: dict) -> Counter:
        cached = self._feat.get(row["id"])
        if cached and cached[0] == row["text"]:
            return cached[1]
        f = features(row["text"] + " " + (row.get("tags") or ""))
        if len(self._feat) > 6000:
            self._feat.clear()
        self._feat[row["id"]] = (row["text"], f)
        return f

    def _vec(self, mid: int, text: str, compute: bool = False):
        """Stored embedding for a memory. Only computes a missing one when asked (never one HTTP call per memory during a search)."""
        if not self.embedder:
            return None
        row = self.db.one("SELECT vec FROM memory_vec WHERE id=?", (mid,))
        if row:
            return json.loads(row["vec"])
        if not compute:
            return None
        v = self._embed(text)
        if v:
            self.db.run("INSERT OR REPLACE INTO memory_vec VALUES (?,?)", (mid, json.dumps(v)))
        return v

    def _sim(self, q_text: str, q_feat: Counter, row: dict, q_vec=None) -> float:
        sim = cosine(q_feat, self._features(row))
        if q_vec is not None:
            mv = self._vec(row["id"], row["text"])
            if mv and len(mv) == len(q_vec):
                dot = sum(x * y for x, y in zip(q_vec, mv))
                nq, nm = math.sqrt(sum(x * x for x in q_vec)), math.sqrt(sum(y * y for y in mv))
                if nq and nm:
                    sim = 0.4 * sim + 0.6 * (dot / (nq * nm))
        return sim

    def _live(self, kind: str | None = None, limit: int = 4000) -> list[dict]:
        now = time.time()
        sql = "SELECT * FROM memories WHERE superseded_by IS NULL AND (expires IS NULL OR expires>?)"
        args: list = [now]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        return self.db.query(sql + " ORDER BY ts DESC LIMIT ?", args + [limit])

    # ---- writing
    def add(self, text: str, kind: str = "fact", tags: str = "", importance: int = 1, expires_days: float | None = None,
            correct: bool | None = None, source: str = "") -> int:
        """Remember something. Near-duplicates are merged (the memory just becomes more important); a correction
        ("actually I moved to Boston") supersedes the old, similar memory instead of sitting next to it."""
        text = text.strip()
        if not text:
            raise ValueError("empty memory")
        now = time.time()
        exp = now + expires_days * 86400 if expires_days else None
        row = self.db.one("SELECT id FROM memories WHERE text=? AND kind=? AND superseded_by IS NULL", (text, kind))
        if row:
            self.db.run("UPDATE memories SET ts=?, uses=COALESCE(uses,0)+1 WHERE id=?", (now, row["id"]))
            return row["id"]
        qf = features(text + " " + tags)
        qv = self._embed(text)
        is_corr = bool(correct) if correct is not None else bool(CORRECTION.search(text))
        floor = 0.3 if is_corr else LINK_SIM                   # a correction may be worded very differently from the fact it fixes
        related: list[tuple[float, dict]] = []
        for r in self._live(kind if kind in ("preference", "lesson") else None, 1500):
            if is_corr and r["kind"] != kind:
                continue
            sim = self._sim(text, qf, r, qv if qv else None)
            if sim >= floor:
                related.append((sim, r))
        related.sort(key=lambda x: -x[0])
        if related and related[0][0] >= DUP_SIM and not is_corr:
            best = related[0][1]
            keep_text = text if len(text) > len(best["text"]) else best["text"]
            self.db.run("UPDATE memories SET text=?, ts=?, importance=MIN(5, importance+1), uses=COALESCE(uses,0)+1 WHERE id=?",
                        (keep_text, now, best["id"]))
            self._feat.pop(best["id"], None)
            return best["id"]
        mid = self.db.run("INSERT INTO memories(ts,kind,text,tags,importance,expires,uses,source) VALUES (?,?,?,?,?,?,0,?)",
                          (now, kind, text, tags, importance, exp, str(source or "")[:200]))
        if qv:
            self.db.run("INSERT OR REPLACE INTO memory_vec VALUES (?,?)", (mid, json.dumps(qv)))
        if is_corr and related:
            old = related[0][1]
            self.db.run("UPDATE memories SET superseded_by=? WHERE id=?", (mid, old["id"]))
        for sim, r in related[:3]:
            if r["id"] != mid and not (is_corr and r is related[0][1]):
                self.link(mid, r["id"])
        return mid

    def reindex(self, limit: int = 150) -> int:
        """Embed memories that don't have a vector yet (a few per night, so a big old memory never stalls anything)."""
        if not self.embedder:
            return 0
        n = 0
        for r in self.db.query("SELECT id,text FROM memories WHERE superseded_by IS NULL AND id NOT IN (SELECT id FROM memory_vec) LIMIT ?", (limit,)):
            if self._vec(r["id"], r["text"], compute=True):
                n += 1
        return n

    def correct(self, old_id: int, new_text: str) -> int:
        old = self.db.one("SELECT * FROM memories WHERE id=?", (old_id,))
        if not old:
            raise ValueError(f"no memory #{old_id}")
        new_text = new_text.strip()
        if not new_text:
            raise ValueError("empty memory")
        if new_text == old["text"]:
            return old_id
        # An explicit correction from you always replaces the old text exactly. (Going through add() would merge it back
        # into the very memory being corrected, because the two are so similar, and keep the OLD wording.)
        mid = self.db.run("INSERT INTO memories(ts,kind,text,tags,importance,expires,uses,source) VALUES (?,?,?,?,?,?,0,?)",
                          (time.time(), old["kind"], new_text, old["tags"], max(old["importance"] or 1, 2), old.get("expires"),
                           "your correction" + (f" (was: {old.get('source')})" if old.get("source") else "")))
        self.db.run("UPDATE memories SET superseded_by=? WHERE id=?", (mid, old_id))
        qv = self._embed(new_text)
        if qv:
            self.db.run("INSERT OR REPLACE INTO memory_vec VALUES (?,?)", (mid, json.dumps(qv)))
        self._feat.pop(old_id, None)
        return mid

    def link(self, a: int, b: int) -> None:
        if a != b:
            lo, hi = sorted((a, b))
            self.db.run("INSERT OR IGNORE INTO memory_links VALUES (?,?)", (lo, hi))

    def related(self, mid: int, n: int = 4) -> list[dict]:
        rows = self.db.query("SELECT CASE WHEN a=? THEN b ELSE a END AS other FROM memory_links WHERE a=? OR b=?", (mid, mid, mid))
        out = []
        for r in rows:
            m = self.db.one("SELECT id,kind,text,tags,ts FROM memories WHERE id=? AND superseded_by IS NULL", (r["other"],))
            if m:
                out.append(m)
        return out[:n]

    def prune(self, now: float | None = None) -> dict:
        """Delete expired memories and old superseded ones; forget stale, never-used, low-importance facts after a year."""
        now = now or time.time()
        a = self.db.run("DELETE FROM memories WHERE expires IS NOT NULL AND expires<?", (now,))
        b = self.db.run("DELETE FROM memories WHERE superseded_by IS NOT NULL AND ts<?", (now - 30 * 86400,))
        c = self.db.run("DELETE FROM memories WHERE kind='fact' AND importance<=1 AND COALESCE(uses,0)=0 AND ts<? AND tags='auto-learned'",
                        (now - 365 * 86400,))
        self.db.run("DELETE FROM memory_links WHERE a NOT IN (SELECT id FROM memories) OR b NOT IN (SELECT id FROM memories)")
        self.db.run("DELETE FROM memory_vec WHERE id NOT IN (SELECT id FROM memories)")
        return {"expired": a, "superseded": b, "stale": c}

    # ---- reading
    def _strength(self, r: dict, now: float) -> float:
        """Importance (1-5) plus a bonus for use, fading with age. Preferences and lessons barely fade."""
        age_days = max(0.0, (now - (r.get("last_used") or r["ts"])) / 86400)
        half = 3650 if r["kind"] in ("preference", "lesson") else 120
        fade = 0.5 ** (age_days / half)
        return (r["importance"] or 1) * (0.55 + 0.45 * fade) + min(1.0, 0.15 * (r.get("uses") or 0))

    def search(self, query: str, k: int = 5, kind: str | None = None, expand: bool = False) -> list[dict]:
        now = time.time()
        cand: dict[int, dict] = {}
        fts_rank: dict[int, int] = {}
        q = fts_query(query)
        if q:
            sql = ("SELECT m.* FROM memories_fts f JOIN memories m ON m.id=f.rowid "
                   "WHERE memories_fts MATCH ? AND m.superseded_by IS NULL AND (m.expires IS NULL OR m.expires>?) "
                   + ("AND m.kind=? " if kind else "") + "ORDER BY bm25(memories_fts) LIMIT 30")
            try:
                for i, r in enumerate(self.db.query(sql, (q, now, kind) if kind else (q, now))):
                    cand[r["id"]] = r
                    fts_rank[r["id"]] = i
            except Exception:  # noqa: BLE001 - malformed FTS input must never break recall
                pass
        qf = features(query)
        qv = self._embed(query)
        for r in self._live(kind, 2500):
            cand.setdefault(r["id"], r)
        scored = []
        for r in cand.values():
            sim = self._sim(query, qf, r, qv)
            lex = 1.0 / (1 + 0.25 * fts_rank[r["id"]]) if r["id"] in fts_rank else 0.0
            rel = 0.7 * sim + 0.3 * lex
            if rel < 0.12:
                continue
            scored.append((rel * (0.5 + 0.1 * self._strength(r, now)), r))
        scored.sort(key=lambda x: -x[0])
        out = [r for _, r in scored[:k]]
        if out:
            ids = [r["id"] for r in out]
            self.db.run(f"UPDATE memories SET uses=COALESCE(uses,0)+1, last_used=? WHERE id IN ({','.join('?' * len(ids))})", [now] + ids)
        if expand and out:                                         # pull in one linked neighbour for extra context
            have = {r["id"] for r in out}
            for r in list(out)[:2]:
                for nb in self.related(r["id"], 1):
                    if nb["id"] not in have and len(out) < k + 2:
                        out.append(nb)
                        have.add(nb["id"])
        return [{"id": r["id"], "kind": r["kind"], "text": r["text"], "tags": r.get("tags", ""), "ts": r["ts"]} for r in out]

    def recent(self, n: int = 10, kind: str | None = None) -> list[dict]:
        """Return current, unexpired memories; expired entries must not reappear in recent-memory views."""
        now = time.time()
        sql = "SELECT * FROM memories WHERE superseded_by IS NULL AND (expires IS NULL OR expires>?)"
        args: list = [now]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        return self.db.query(sql + " ORDER BY ts DESC LIMIT ?", args + [n])

    def export(self, folder=None) -> tuple[str, int]:
        """Write every live memory to a readable JSON file you keep (blueprint 268/283). Text is passed through the secret
        redactor on the way out. Returns (path, count). There is deliberately no import: an imported file would become
        prompt context, so it would be a way to plant instructions."""
        import json as _json
        from pathlib import Path as _P
        from ..paths import expand as _expand
        from ..util import redact
        rows = self._live(limit=100000)
        items = [{"id": r["id"], "kind": r["kind"], "text": redact(str(r["text"])), "tags": redact(str(r.get("tags") or "")),
                  "importance": r.get("importance"), "saved": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"] or 0)),
                  "expires": (time.strftime("%Y-%m-%d", time.localtime(r["expires"])) if r.get("expires") else None)} for r in rows]
        base = _P(folder) if folder else _P(_expand("~/Downloads"))         # Downloads as Windows has it
        base.mkdir(parents=True, exist_ok=True)
        out = base / f"Pakman memories {time.strftime('%Y-%m-%d %H%M')}.json"
        tmp = out.with_suffix(".tmp")
        tmp.write_text(_json.dumps({"exported": time.strftime("%Y-%m-%d %H:%M"), "count": len(items), "memories": items},
                                   indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(out)
        return str(out), len(items)

    def forget(self, memory_id: int) -> bool:
        """Forget a memory AND the older versions it replaced (forgetting must not leave the old wording behind)."""
        ids = [r["id"] for r in self.history(memory_id)] or [memory_id]
        n = 0
        for i in ids:
            self.db.run("DELETE FROM memory_links WHERE a=? OR b=?", (i, i))
            self.db.run("DELETE FROM memory_vec WHERE id=?", (i,))
            n += self.db.run("DELETE FROM memories WHERE id=?", (i,))
            self._feat.pop(i, None)
        return n > 0

    def sources(self) -> list[dict]:
        """Where current memories came from, with counts (blueprint 276)."""
        return self.db.query("SELECT COALESCE(NULLIF(source, ''), 'not recorded (older memory)') AS source, COUNT(*) AS n "
                             "FROM memories WHERE superseded_by IS NULL GROUP BY 1 ORDER BY n DESC")

    def from_source(self, source: str) -> list[dict]:
        src = (source or "").strip()
        if not src:
            return []
        return self.db.query("SELECT id, kind, text, source FROM memories WHERE superseded_by IS NULL AND source LIKE ? ESCAPE '\\' "
                             "ORDER BY id", ("%" + src.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",))

    def forget_source(self, source: str) -> int:
        """Forget every memory that came from `source` (and the older versions each replaced). The source itself (a file,
        a page) is never deleted here; it is yours."""
        n = 0
        for r in self.from_source(source):
            n += 1 if self.forget(r["id"]) else 0
        return n

    def count(self) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM memories WHERE superseded_by IS NULL")["n"]

    def history(self, memory_id: int) -> list[dict]:
        """A memory and what it replaced, newest first."""
        out, cur = [], self.db.one("SELECT * FROM memories WHERE id=?", (memory_id,))
        seen = set()
        while cur and cur["id"] not in seen:
            seen.add(cur["id"])
            out.append(cur)
            cur = self.db.one("SELECT * FROM memories WHERE superseded_by=?", (cur["id"],))
        return out

    # ---- episodes
    def add_episode(self, source: str, prompt: str, answer: str, tools: list[str], ok: bool = True) -> int:
        return self.db.run("INSERT INTO episodes(ts,source,prompt,answer,tools,ok) VALUES (?,?,?,?,?,?)",
                           (time.time(), source, prompt[:2000], answer[:4000], ",".join(tools), int(ok)))

    def episodes(self, n: int = 10) -> list[dict]:
        return self.db.query("SELECT * FROM episodes ORDER BY ts DESC LIMIT ?", (n,))

    def similar_episodes(self, query: str, k: int = 2, min_sim: float = 0.45, only_ok: bool = True) -> list[dict]:
        """Past requests that look like this one (with the tools that worked): 'last time you asked this, I did X'."""
        qf = features(query)
        if not qf:
            return []
        rows = self.db.query("SELECT * FROM episodes WHERE ts>? " + ("AND ok=1 " if only_ok else "") + "AND source!='companion' ORDER BY ts DESC LIMIT 400",
                             (time.time() - 120 * 86400,))
        scored = []
        for r in rows:
            sim = cosine(qf, features(r["prompt"]))
            if sim >= min_sim and r["prompt"].strip().lower() != query.strip().lower():
                scored.append((sim, r))
        scored.sort(key=lambda x: -x[0])
        return [r for _, r in scored[:k]]
