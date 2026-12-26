"""Evolve: Pakman's standing job is to get better. It never stops looking for what's weak and works on it in the background.

Each cycle it
  1. WATCHES   - gathers signals: how often it mishears you, which tools keep failing (and where in its own code), how slow it is;
  2. TUNES     - makes small, bounded, reversible settings changes on its own (every one is logged and can be undone);
  3. LEARNS    - turns repeated mistakes into lessons, queues study topics for the things it keeps getting wrong, consolidates what it
                 has seen, and runs its curiosity/study cycle (teaching itself);
  4. CODES     - when a failure points into one of its own modules, it writes a fix, tests the WHOLE test-suite on a staged copy, and
                 queues the passing fix for you. It only installs a fix by itself if you turned `evolve.auto_apply` on, and then only
                 small, tested ones with no new risky behaviour. The security core and the self-improvement code itself are off limits.
Honest limits: the quality of code it writes is only as good as the model you run it on, and a fix can't be proven correct beyond the
tests that exist - so fixes wait for your OK by default and are always one command from undone."""
from __future__ import annotations

import re
import threading
import time

from ..dev.selfimprove import SelfImprover

TUNE_BOUNDS = {"voice.min_command_conf": (0.45, 0.85)}
MAX_AUTO_LINES = 40


class Evolve:
    def __init__(self, app, now=time.time):
        self.app, self.now = app, now
        self.db = app.db
        self.db.script("""CREATE TABLE IF NOT EXISTS evolve_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, text TEXT, undo TEXT);
                          CREATE TABLE IF NOT EXISTS evolve_tried(key TEXT PRIMARY KEY, ts REAL, outcome TEXT);""")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last_run = 0.0
        self.last_error = ""
        self.cycles = 0

    # ------------------------------------------------------------------ plumbing
    @property
    def cfg(self):
        return self.app.cfg

    def log(self, kind: str, text: str, undo: str = "") -> None:
        self.db.run("INSERT INTO evolve_log(ts,kind,text,undo) VALUES(?,?,?,?)", (self.now(), kind, text[:400], undo))
        try:
            self.app.audit.log("evolve", kind=kind, text=text[:200])
            if kind in ("code_ready", "applied", "tuned"):
                self.app.bus.publish("evolve", kind=kind, text=text[:200])
        except Exception:  # noqa: BLE001
            pass

    def _today(self, kind: str) -> int:
        start = self.now() - 86400
        return self.db.one("SELECT COUNT(*) n FROM evolve_log WHERE kind=? AND ts>?", (kind, start))["n"]

    # ------------------------------------------------------------------ 1. watch
    def signals(self) -> list[dict]:
        out: list[dict] = []
        fx = getattr(self.app, "voicefix", None)
        if fx is not None:
            try:
                st = fx.stats(7)
                if st.get("heard", 0) >= 20:
                    rate = fx.trouble_rate(7)
                    out.append({"key": "voice-trouble", "area": "hearing", "value": rate,
                                "text": f"{int(rate * 100)}% of what I heard needed repair or a re-ask"})
            except Exception:  # noqa: BLE001
                pass
        try:
            for m in self.app.mistakes.top(8):
                if m["count"] >= 2:
                    out.append({"key": f"mistake:{m['key']}", "area": "reliability", "value": m["count"], "row": m,
                                "text": f"{m['tool']} failed {m['count']}x ({m['category']})"})
        except Exception:  # noqa: BLE001
            pass
        return out

    # ------------------------------------------------------------------ 2. tune (safe, bounded, undoable)
    def tune(self, sigs: list[dict]) -> list[str]:
        done = []
        if not self.cfg.get("evolve.tune", True):
            return done
        for s in sigs:
            if s["key"] != "voice-trouble":
                continue
            key = "voice.min_command_conf"
            lo, hi = TUNE_BOUNDS[key]
            cur = float(self.cfg.get(key, 0.6))
            new = cur
            if s["value"] > 0.25 and cur < hi:
                new = min(hi, round(cur + 0.05, 2))
            elif s["value"] < 0.05 and cur > lo and self._today("tuned") == 0:
                new = max(lo, round(cur - 0.05, 2))
            if new != cur and self._today("tuned") < 2:
                self.cfg.set(key, new)
                msg = f"{key}: {cur} -> {new} ({s['text']})"
                self.log("tuned", msg, undo=f"{key}={cur}")
                done.append(msg)
        return done

    # ------------------------------------------------------------------ 3. learn / teach itself
    def learn(self) -> list[str]:
        done = []
        a = self.app
        try:
            for m in a.mistakes.top(6) if self.cfg.get("evolve.study_mistakes", False) else []:   # off: web articles about its own errors taught it nothing (user's request)
                if m["count"] >= 3 and self.db.one("SELECT 1 FROM evolve_tried WHERE key=?", ("study:" + m["key"],)) is None:
                    topic = f"how to avoid {m['category'].replace('_', ' ')} errors when using {m['tool']}"
                    a.curiosity.add(topic, "I keep getting this wrong", 4)
                    self.db.run("INSERT OR REPLACE INTO evolve_tried(key,ts,outcome) VALUES(?,?,?)", ("study:" + m["key"], self.now(), "queued"))
                    self.log("study_queued", topic)
                    done.append("to study: " + topic)
        except Exception as e:  # noqa: BLE001
            self.last_error = f"learn: {e}"
        try:
            lessons = a.mistakes.lessons()
            if lessons:
                done.append(f"{len(lessons)} lesson(s) active in my prompt")
            a.learning.consolidate(a.traces)
        except Exception as e:  # noqa: BLE001
            self.last_error = f"consolidate: {e}"
        loop = getattr(a, "learnloop", None)
        if loop is not None and self.cfg.get("learning.record_execution_details", False):
            try:                                              # your corrections -> lessons (auto, benchmark-gated) and shortcut proposals
                for line in loop.cycle():
                    self.log("learned_change", line)
                    done.append(line)
            except Exception as e:  # noqa: BLE001
                self.last_error = f"learnloop: {e}"
        if self.cfg.get("evolve.exam", True):
            try:                                              # once a day: quiz myself with real requests, and learn from every wrong answer
                key = "exam:" + time.strftime("%Y%m%d")
                if self.db.one("SELECT 1 FROM evolve_tried WHERE key=?", (key,)) is None and a.router.backends:
                    from ..core import exam as _exam
                    res = _exam.run(a, brain=True)
                    self.db.run("INSERT OR REPLACE INTO evolve_tried(key,ts,outcome) VALUES(?,?,?)", (key, self.now(), f"{res['brain_ok']}/{res['brain_tested']}"))
                    self.log("exam", f"routing {res['route_ok']}/{res['total']}; brain {res['brain_ok']}/{res['brain_tested']}; {len(res['learned'])} lesson(s)")
                    done.append(f"self-exam: brain {res['brain_ok']}/{res['brain_tested']}, learned {len(res['learned'])}")
            except Exception as e:  # noqa: BLE001
                self.last_error = f"exam: {e}"
        if self.cfg.get("evolve.study", True):
            try:
                got = a.curiosity.cycle()
                if got:
                    self.log("studied", "; ".join(str(g) for g in got)[:300])
                    done.append(f"studied {len(got)} topic(s)")
            except Exception as e:  # noqa: BLE001
                self.last_error = f"study: {e}"
        return done

    # ------------------------------------------------------------------ 4. code
    @staticmethod
    def target_of(row: dict) -> str | None:
        """Which of Pakman's own modules does this failure point into? (None if unknown or off limits.)"""
        text = f"{row.get('error', '')}\n{row.get('example_args', '')}"
        hits = re.findall(r"pacman_ai[\\/]([\w\\/]+\.py)", text)
        for h in reversed(hits):                         # innermost frame last
            rel = h.replace("\\", "/")
            if not SelfImprover.is_protected(rel):
                return rel
        return None

    def code_fix(self, sigs: list[dict]) -> str:
        imp = self.app.improver
        if not self.cfg.get("evolve.code", True):
            return ""
        if self._today("code_ready") + self._today("code_failed") >= int(self.cfg.get("evolve.max_proposals_per_day", 3)):
            return ""
        for s in sigs:
            row = s.get("row")
            if not row or row["count"] < 2:
                continue
            target = self.target_of(row)
            if not target or self.db.one("SELECT 1 FROM evolve_tried WHERE key=?", ("code:" + s["key"],)):
                continue
            self.db.run("INSERT OR REPLACE INTO evolve_tried(key,ts,outcome) VALUES(?,?,?)", ("code:" + s["key"], self.now(), "trying"))
            goal = f"Fix this recurring failure without changing any public names: {row['error'][:300]}"
            try:
                prop = imp.propose(goal, target)
                ok, report = imp.evaluate(prop)
            except Exception as e:  # noqa: BLE001
                self.db.run("UPDATE evolve_tried SET outcome=? WHERE key=?", (str(e)[:100], "code:" + s["key"]))
                self.log("code_failed", f"{target}: {e}")
                return f"couldn't write a fix for {target}: {e}"
            if not ok:
                self.db.run("UPDATE evolve_tried SET outcome='tests failed' WHERE key=?", ("code:" + s["key"],))
                self.log("code_failed", f"{target}: the fix failed its tests, discarded")
                imp.pending.pop(prop.id, None)
                return f"a fix for {target} failed the tests - discarded"
            changed = sum(1 for l in prop.diff.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---")))
            self.db.run("UPDATE evolve_tried SET outcome=? WHERE key=?", (f"ready {prop.id}", "code:" + s["key"]))
            if self.cfg.get("evolve.auto_apply", False) and not prop.warnings and changed <= MAX_AUTO_LINES:
                msg = imp.apply(prop.id)
                self.log("applied", f"{target}: {msg}")
                return f"fixed {target} (tests passed, auto-applied): {msg}"
            self.log("code_ready", f"{target}: tested fix ready, id {prop.id} ({changed} lines). Say: approve improvement {prop.id}")
            return f"a tested fix for {target} is waiting for your OK (id {prop.id})"
        return ""

    # ------------------------------------------------------------------ the cycle
    def run_once(self) -> dict:
        if not self._lock.acquire(blocking=False):
            return {"busy": True}
        try:
            self.cycles += 1
            self.last_run = self.now()
            res = {"signals": [], "tuned": [], "learned": [], "code": ""}
            sigs = self.signals()
            res["signals"] = [s["text"] for s in sigs]
            for name, fn in (("tuned", lambda: self.tune(sigs)), ("learned", self.learn), ("code", lambda: self.code_fix(sigs))):
                try:
                    res[name] = fn()
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"{name}: {e}"
            self.log("cycle", f"{len(sigs)} signal(s); tuned {len(res['tuned'])}; learned {len(res['learned'])}; code: {res['code'] or 'nothing'}")
            return res
        finally:
            self._lock.release()

    # ------------------------------------------------------------------ you in the loop
    def queue(self) -> list[dict]:
        return [{"id": p.id, "target": p.target, "goal": p.goal, "tested": p.tested, "report": p.test_report, "warnings": p.warnings, "diff": p.diff}
                for p in self.app.improver.pending.values() if p.tested and "FAILED" not in p.test_report]

    def approve(self, pid: str) -> str:
        msg = self.app.improver.apply(pid)
        self.log("applied", msg)
        return msg

    def reject(self, pid: str) -> str:
        if self.app.improver.pending.pop(pid, None) is None:
            raise KeyError(f"no waiting improvement '{pid}'")
        self.log("rejected", f"improvement {pid} rejected")
        return "discarded"

    def undo(self) -> str:
        """Undo the last automatic settings change; if none is left, roll back the last code improvement."""
        r = self.db.one("SELECT * FROM evolve_log WHERE kind='tuned' AND undo!='' ORDER BY id DESC LIMIT 1")
        if r:
            k, v = r["undo"].split("=", 1)
            self.cfg.set(k, float(v))
            self.db.run("UPDATE evolve_log SET undo='' WHERE id=?", (r["id"],))
            self.log("undone", f"restored {k} to {v}")
            return f"restored {k} to {v}"
        msg = self.app.improver.rollback()
        self.log("undone", msg)
        return msg

    def status(self) -> str:
        on = self.cfg.get("evolve.enabled", True)
        rows = self.db.query("SELECT ts,kind,text FROM evolve_log WHERE kind!='cycle' ORDER BY id DESC LIMIT 8")
        q = self.queue()
        lines = [f"Self-improvement is {'ON' if on else 'OFF'}: {self.cycles} cycle(s) this session; auto-apply code is {'ON' if self.cfg.get('evolve.auto_apply', False) else 'off (fixes wait for your OK)'}."]
        if q:
            lines.append("Waiting for your OK: " + "; ".join(f"{p['id']} ({p['target']})" for p in q))
        if rows:
            lines.append("Recently:")
            lines += [f"- {time.strftime('%b %d %H:%M', time.localtime(r['ts']))} {r['kind']}: {r['text']}" for r in rows]
        else:
            lines.append("Nothing yet - it starts working a few minutes after launch.")
        if self.last_error:
            lines.append(f"Last hiccup: {self.last_error}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ background thread
    def start(self) -> None:
        if not self.cfg.get("evolve.enabled", True) or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="pacman-evolve", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        if self._stop.wait(180):                         # let startup finish first
            return
        while not self._stop.is_set():
            try:
                if self.cfg.get("evolve.enabled", True):
                    self.run_once()
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)
            self._stop.wait(max(5, float(self.cfg.get("evolve.interval_minutes", 30))) * 60)
