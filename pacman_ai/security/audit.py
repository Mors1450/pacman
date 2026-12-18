"""Tamper-evident audit trail: an append-only JSONL file where every entry is hash-chained
to the one before it. Editing or deleting any past line breaks verification."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from .. import paths
from ..util import deep_redact

GENESIS = "0" * 64


def _digest(entry: dict) -> str:
    body = {k: entry[k] for k in ("seq", "ts", "kind", "data", "prev")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.file("audit.log")
        self._lock = threading.Lock()
        self._seq = 0
        self._prev = GENESIS
        if self.path.exists():
            last = None
            with open(self.path, "rb") as f:
                for line in f:
                    if line.strip():
                        last = line
            if last:
                try:
                    e = json.loads(last)
                    self._seq, self._prev = e["seq"], e["hash"]
                except (ValueError, KeyError):
                    pass
        else:
            self.path.touch(mode=0o600)

    def log(self, event: str, /, **data) -> dict:
        with self._lock:
            self._seq += 1
            entry = {"seq": self._seq, "ts": round(time.time(), 3), "kind": event,
                     "data": deep_redact(data), "prev": self._prev}
            entry["hash"] = _digest(entry)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._prev = entry["hash"]
            return entry

    def tail(self, n: int = 50) -> list[dict]:
        """The last n entries. Reads backwards from the end of the file, so it stays instant however big the log grows
        (the app's pages ask for this every second or two)."""
        if n <= 0 or not self.path.exists():
            return []
        with open(self.path, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos, buf, lines = f.tell(), b"", []
            while pos > 0 and len(lines) <= n:
                step = min(65536, pos)
                pos -= step
                f.seek(pos)
                buf = f.read(step) + buf
                lines = buf.split(b"\n")
            if pos > 0:
                lines = lines[1:]                                 # the first piece may be a partial line
        out: list[dict] = []
        for line in reversed(lines):                              # parse only the last n entries, newest first
            if len(out) >= n:
                break
            if not line.strip():
                continue
            try:
                out.append(json.loads(line.decode("utf-8")))
            except (ValueError, UnicodeDecodeError):
                continue
        return out[::-1]

    def verify(self) -> tuple[bool, int, str]:
        """Returns (ok, entries_checked, message)."""
        prev, seq, count = GENESIS, 0, 0
        with open(self.path, encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    return False, count, f"line {lineno}: unreadable entry"
                seq += 1
                if e.get("seq") != seq:
                    return False, count, f"line {lineno}: sequence gap (entry deleted or reordered)"
                if e.get("prev") != prev:
                    return False, count, f"line {lineno}: chain broken"
                if _digest(e) != e.get("hash"):
                    return False, count, f"line {lineno}: entry was modified"
                prev, count = e["hash"], count + 1
        return True, count, "audit trail intact"
