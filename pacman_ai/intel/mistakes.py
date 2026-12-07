"""Mistake analysis: every failed or denied tool call is categorised and de-duplicated, recurring problems
are surfaced, and the top lessons are fed back into the prompt so Pakman stops repeating them."""
from __future__ import annotations

import json
import re
import time

CATEGORIES = [
    ("denied", r"denied by|declined|blocked:|emergency stop"),
    ("permission", r"permission denied|eacces|operation not permitted|not permitted"),
    ("not_found", r"no such file|not found|filenotfound|unknown tool|command not found|does not exist"),
    ("timeout", r"timed out|timeout"),
    ("network", r"connection|resolve|unreachable|ssl|http \d{3}|urlerror|name or service"),
    ("dependency", r"modulenotfound|importerror|not installed|no module|is required"),
    ("bad_args", r"missing arguments|typeerror|unexpected keyword|invalid|valueerror|must be"),
    ("syntax", r"syntaxerror|indentationerror|parse error"),
    ("resource", r"memoryerror|no space left|disk quota"),
]
ADVICE = {
    "denied": "Don't retry a denied action. Explain what was blocked and offer a safer alternative or ask the user.",
    "permission": "Check ownership/permissions first; don't escalate to sudo without asking.",
    "not_found": "Verify the path/command exists (fs.list, system tools) before using it; don't guess names.",
    "timeout": "Use a smaller scope or run it as a background task.",
    "network": "Check connectivity once; if offline, fall back to local knowledge and say so.",
    "dependency": "A package/tool is missing - tell the user what to install instead of looping.",
    "bad_args": "Re-read the tool's argument list before calling it again.",
    "syntax": "Run dev.analyze on the file before executing it.",
    "resource": "Free disk/memory or reduce the workload before retrying.",
    "other": "Inspect the error text carefully and change approach instead of repeating the call.",
}


def categorize(error: str) -> str:
    low = error.lower()
    for name, pat in CATEGORIES:
        if re.search(pat, low):
            return name
    return "other"


class MistakeAnalyzer:
    def __init__(self, db):
        self.db = db
        db.script("""
        CREATE TABLE IF NOT EXISTS mistakes(id INTEGER PRIMARY KEY, key TEXT UNIQUE, tool TEXT, category TEXT,
            example_args TEXT, error TEXT, count INTEGER DEFAULT 1, first_seen REAL, last_seen REAL, source TEXT);
        """)

    def record(self, tool: str, args: dict, error: str, source: str = "") -> int:
        cat = categorize(error)
        norm = re.sub(r"\d+", "#", error.lower())[:80]
        key = f"{tool}|{cat}|{norm}"
        now = time.time()
        row = self.db.one("SELECT id FROM mistakes WHERE key=?", (key,))
        if row:
            self.db.run("UPDATE mistakes SET count=count+1, last_seen=? WHERE id=?", (now, row["id"]))
            return row["id"]
        return self.db.run(
            "INSERT INTO mistakes(key,tool,category,example_args,error,first_seen,last_seen,source) VALUES (?,?,?,?,?,?,?,?)",
            (key, tool, cat, json.dumps(args, default=str)[:300], error[:500], now, now, source))

    def top(self, n: int = 10) -> list[dict]:
        return self.db.query("SELECT * FROM mistakes ORDER BY count DESC, last_seen DESC LIMIT ?", (n,))

    def lessons(self, n: int = 4, min_count: int = 2) -> list[str]:
        """Short rules derived from recurring mistakes, for the system prompt."""
        out = []
        for m in self.db.query("SELECT * FROM mistakes WHERE count>=? ORDER BY count DESC, last_seen DESC LIMIT ?", (min_count, n)):
            out.append(f"({m['tool']}, seen {m['count']}x) {ADVICE.get(m['category'], ADVICE['other'])}")
        return out

    def report(self) -> str:
        rows = self.top(12)
        if not rows:
            return "No mistakes recorded yet."
        cats: dict[str, int] = {}
        for r in self.db.query("SELECT category, SUM(count) AS c FROM mistakes GROUP BY category"):
            cats[r["category"]] = r["c"]
        lines = ["MISTAKE ANALYSIS", "", "By category: " + ", ".join(f"{k}={v}" for k, v in sorted(cats.items(), key=lambda x: -x[1])), ""]
        for r in rows:
            lines.append(f"  x{r['count']:<3} {r['tool']:20} [{r['category']}] {r['error'][:90].replace(chr(10), ' ')}")
            lines.append(f"        -> {ADVICE.get(r['category'], ADVICE['other'])}")
        return "\n".join(lines)

    def clear(self) -> None:
        self.db.run("DELETE FROM mistakes")
