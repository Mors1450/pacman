"""Which phrases route to a different tool than at an older commit (catches a new parser rule stealing phrases).

    py scripts/dev/phrase_diff.py 740ea7c            # compare HEAD's working tree with that commit

Phrases come from the tests (intent("..."), exam/taskbench tuples) and the UI's data-say buttons. Every change is printed
for a person to judge; nothing is decided automatically."""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def phrases() -> list[str]:
    out = set()
    files = glob.glob(os.path.join(ROOT, "tests", "*.py")) + glob.glob(os.path.join(ROOT, "pacman_ai", "core", "*.py")) + \
        glob.glob(os.path.join(ROOT, "pacman_ai", "winapp", "ui", "*.html"))
    rx = re.compile(r'(?:intent|I|i)\(\s*"([^"\\]{3,90})"\s*\)|data-say="([^"]{3,90})"|\("([a-z][^"\\]{3,80})", \{"[a-z]+\.')
    for f in files:
        with open(f, encoding="utf-8", errors="ignore") as fh:
            for m in rx.finditer(fh.read()):
                out.add((m.group(1) or m.group(2) or m.group(3)).strip())
    return sorted(out)


RUN = """import sys, json
sys.path.insert(0, sys.argv[1])
from pacman_ai.core import offline
res = {}
for q in json.load(open(sys.argv[2])):
    try:
        res[q] = (offline.intent(q) or {}).get("tool")
    except Exception as e:
        res[q] = "ERROR " + type(e).__name__
json.dump(res, open(sys.argv[3], "w"))
"""


def routes(tree: str, qs: list[str]) -> dict:
    with tempfile.TemporaryDirectory() as d:
        qf, of, sf = os.path.join(d, "q.json"), os.path.join(d, "o.json"), os.path.join(d, "run.py")
        json.dump(qs, open(qf, "w"))
        open(sf, "w").write(RUN)
        subprocess.run([sys.executable, "-I", sf, tree, qf, of], check=True, capture_output=True)
        return json.load(open(of))


def main() -> int:
    ref = sys.argv[1] if len(sys.argv) > 1 else "HEAD~20"
    qs = phrases()
    old = tempfile.mkdtemp(prefix="pm-phrase-")
    subprocess.run(["git", "-C", ROOT, "worktree", "add", "-q", "--detach", old, ref], check=True)
    try:
        a, b = routes(old, qs), routes(ROOT, qs)
    finally:
        subprocess.run(["git", "-C", ROOT, "worktree", "remove", "--force", old], capture_output=True)
    changed = [(q, a[q], b[q]) for q in qs if a.get(q) != b.get(q)]
    print(f"{len(qs)} phrases, {len(changed)} route differently than at {ref}:")
    for q, x, y in changed:
        print(f"  {q!r}: {x} -> {y}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
