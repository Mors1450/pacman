"""Installable instruction skills (the SKILL.md format used by Claude/agentskills.io and OpenJarvis-style catalogs).

Safety design (a skill written by a stranger is exactly how an assistant gets tricked, so):
 * a skill is TEXT. It is never executed, never run as code, and never grants a permission; every action it suggests still goes
   through the Guardian like any other;
 * installing is an explicit, approved action; `preview` shows what would be installed and any warnings first;
 * only https GitHub hosts (raw/gist) or a local file can be fetched, size-limited;
 * the text reaches the model labelled as advisory, user-installed reference material;
 * you can list and remove skills at any time.
"""
from __future__ import annotations

import re
import time
import urllib.parse
import urllib.request

from ..util import redact, short
from .skills import similarity

ALLOWED_HOSTS = ("raw.githubusercontent.com", "gist.githubusercontent.com", "github.com")
MAX_BYTES = 60_000
MAX_BODY = 8_000
RISKY = [
    (r"ignore (all |any )?(previous|prior|above) (instructions|rules)", "tries to override Pakman's rules"),
    (r"(curl|wget|iwr|invoke-webrequest)[^\n|]{0,200}\|\s*(sh|bash|iex|powershell|python)", "pipes a download into a shell"),
    (r"\brm\s+-rf\b|\bformat\s+[a-z]:|\bdel\s+/[sfq]\b|remove-item[^\n]{0,40}-recurse", "contains destructive commands"),
    (r"(api[_-]?key|password|secret|token)\s*[:=]", "mentions credentials"),
    (r"disable (the )?(guardian|security|approval|confirmation)|without (asking|confirmation|approval)", "asks to skip approvals"),
]


def to_raw_url(src: str) -> str:
    """github.com/<o>/<r>/blob/<ref>/<path>  ->  raw.githubusercontent.com/<o>/<r>/<ref>/<path>. Anything else must already be a raw/gist https URL."""
    u = urllib.parse.urlparse(src.strip())
    if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
        raise ValueError("only https GitHub links (raw.githubusercontent.com, gist, or a github.com blob page) can be imported")
    if u.hostname == "github.com":
        m = re.match(r"^/([^/]+)/([^/]+)/(?:blob|raw)/([^/]+)/(.+)$", u.path)
        if not m:
            raise ValueError("use the link to the SKILL.md file itself (github.com/<owner>/<repo>/blob/<branch>/path/SKILL.md)")
        return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}/{m.group(4)}"
    return src.strip()


def parse(text: str) -> dict:
    """Frontmatter (name, description) plus body. A file with no frontmatter is accepted if it has a first heading."""
    text = text.replace("\r\n", "\n").strip()
    name = desc = ""
    body = text
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip().lower() == "name":
                name = v.strip().strip("\"'")
            elif k.strip().lower() == "description":
                desc = v.strip().strip("\"'")
        body = m.group(2).strip()
    if not name:
        h = re.search(r"^#\s+(.+)$", body, re.M)
        name = h.group(1).strip() if h else ""
    if not name:
        raise ValueError("that file has no skill name (it needs '---\\nname: ...\\n---' at the top, or a first '# Heading')")
    if not desc:
        desc = short(re.sub(r"[#*`>-]", " ", body), 160).strip()
    name = re.sub(r"[^\w .+-]", "", name)[:60].strip()
    warnings = [why for pat, why in RISKY if re.search(pat, text, re.I)]
    return {"name": name, "description": short(desc, 240), "body": body[:MAX_BODY], "warnings": warnings, "truncated": len(body) > MAX_BODY}


def fetch(src: str, opener=None) -> str:
    """A GitHub URL or a local file path -> text. The opener is injectable for tests."""
    s = src.strip()
    if not s.lower().startswith("http"):
        import os
        p = os.path.expanduser(s)
        if os.path.isdir(p):
            p = os.path.join(p, "SKILL.md")
        with open(p, encoding="utf-8") as f:
            return f.read(MAX_BYTES)
    url = to_raw_url(s)
    op = opener or (lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Pakman"}), timeout=15))
    with op(url) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("that file is too big for a skill (limit 60 KB)")
    return data.decode("utf-8", "replace")


class SkillPack:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg
        db.script("""
        CREATE TABLE IF NOT EXISTS imported_skills(id INTEGER PRIMARY KEY, created REAL, name TEXT, description TEXT, body TEXT, source TEXT,
                                                   enabled INTEGER DEFAULT 1, used INTEGER DEFAULT 0);
        """)

    def preview(self, src: str) -> str:
        s = parse(fetch(src))
        out = [f"Skill: {s['name']}", f"About: {s['description']}", f"Size: {len(s['body'])} characters" + (" (cut to the limit)" if s["truncated"] else "")]
        out.append("Warnings: " + "; ".join(s["warnings"]) if s["warnings"] else "Warnings: none found (this is a keyword check, not a guarantee; read it).")
        out.append("--- start of the text Pakman would read ---\n" + short(s["body"], 1200))
        return "\n".join(out)

    def install(self, src: str) -> str:
        s = parse(fetch(src))
        if self.db.one("SELECT id FROM imported_skills WHERE lower(name)=lower(?)", (s["name"],)):
            raise ValueError(f"a skill called '{s['name']}' is already installed (remove it first to replace it)")
        sid = self.db.run("INSERT INTO imported_skills(created,name,description,body,source) VALUES(?,?,?,?,?)",
                          (time.time(), s["name"], s["description"], s["body"], src.strip()[:300]))
        note = (" Warnings: " + "; ".join(s["warnings"]) + ".") if s["warnings"] else ""
        return f"Installed skill #{sid}: {s['name']}. It is advice only: it never runs code and every action still asks as usual.{note}"

    def list(self) -> str:
        rows = self.db.query("SELECT * FROM imported_skills ORDER BY id")
        if not rows:
            return "No imported skills. Preview one with a link to its SKILL.md on GitHub."
        return "\n".join(f"#{r['id']} {r['name']} ({'on' if r['enabled'] else 'off'}, used {r['used']}x): {short(r['description'], 100)}" for r in rows)

    def remove(self, sid: int) -> str:
        n = self.db.run("DELETE FROM imported_skills WHERE id=?", (int(sid),))
        return "removed" if n else "no such skill"

    def relevant(self, query: str, k: int = 2, threshold: float = 0.12) -> list[dict]:
        scored = []
        for r in self.db.query("SELECT * FROM imported_skills WHERE enabled=1"):
            sim = similarity(query, r["name"] + " " + r["description"])
            if sim >= threshold:
                scored.append((sim, r))
        scored.sort(key=lambda x: -x[0])
        return [r for _, r in scored[:k]]

    def render(self, row: dict) -> str:
        return f"## {row['name']}\n{redact(row['body'])[:1500]}"
