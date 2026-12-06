"""AI phone calls made FOR you: "call Luigi's at +1 416 555 0100 and book a table for three at 7".

An AI voice (Bland AI, a paid calling service: you paste your API key once) phones the business, has the conversation, and
Pakman tells you what was agreed, with the full transcript. A PC can't place a phone call with a talking AI by itself, so a
calling service is required; nothing here pretends otherwise.

Safety rules (not settings):
  - every call asks you first (risk 3), with the number and exactly what the caller will try to do
  - the caller says at the start that it is an AI assistant calling for you
  - it never gives payment details, passwords or ID numbers, and never agrees to pay anything; if asked, it says you'll follow up
  - at most `calls.max_per_hour` calls an hour (default 3), at most `calls.max_minutes` long (default 6)
  - emergency numbers and premium-rate numbers are refused
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request

from ..util import redact, register_secret, short

API = "https://api.bland.ai/v1"
E164 = re.compile(r"^\+[1-9]\d{7,14}$")
BLOCKED = re.compile(r"^\+?(?:1)?(?:911|112|999|000|988)$|^\+1(?:900|976)\d{7}$")


def normalize_number(raw: str, default_country: str = "1") -> str:
    s = re.sub(r"[^\d+]", "", str(raw or ""))
    if s.startswith("00"):
        s = "+" + s[2:]
    if not s.startswith("+"):
        if len(s) == 10:
            s = "+" + default_country + s
        elif len(s) == 11 and s.startswith("1"):
            s = "+" + s
        else:
            s = "+" + s
    if BLOCKED.match(s) or re.fullmatch(r"\+?\d{3}", s):
        raise ValueError("Pakman won't place AI calls to emergency or premium-rate numbers")
    if not E164.match(s):
        raise ValueError(f"'{raw}' doesn't look like a full phone number (include the area code)")
    return s


class AICaller:
    def __init__(self, app, api_base: str = API, opener=None):
        self.app, self.cfg, self.db = app, app.cfg, app.db
        self.api_base = api_base.rstrip("/")
        self.opener = opener or urllib.request.urlopen
        self.poll_secs = 5.0
        self._times: list[float] = []
        self.live: dict | None = None             # the call happening right now, for the Pakman screen
        self.db.script("""CREATE TABLE IF NOT EXISTS ai_calls(id INTEGER PRIMARY KEY, ts REAL, number TEXT, goal TEXT, call_id TEXT,
                          status TEXT, summary TEXT, transcript TEXT, minutes REAL, price REAL)""")

    # ---- setup
    def _key(self) -> str:
        try:
            k = (self.app.vault.get("bland_api_key") or "").strip()
        except Exception:  # noqa: BLE001 - vault locked or missing
            k = ""
        if k:
            register_secret(k)
        return k

    def configured(self) -> bool:
        return bool(self._key())

    def setup(self, api_key: str) -> str:
        k = str(api_key or "").strip()
        if len(k) < 16 or " " in k:
            raise ValueError("that doesn't look like a Bland API key (copy it from app.bland.ai > API keys)")
        try:
            self.app.vault.set("bland_api_key", k)
        except Exception:  # noqa: BLE001
            raise ValueError("the Vault is locked: unlock it in Settings, then try again") from None
        register_secret(k)
        return "Saved. Pakman can now make AI calls for you (it asks you before each one)."

    def status(self) -> str:
        if not self.configured():
            return ("AI calls aren't set up. Make an account at bland.ai, copy your API key, and paste it in the Phone page "
                    "(about 9 cents a minute, paid to Bland). Pakman asks you before every call.")
        rows = self.recent(5)
        return "AI calls are set up." + ("\nRecent:\n" + "\n".join(f"#{r['id']} {r['number']} - {r['status']}: {short(r['summary'] or r['goal'], 90)}" for r in rows) if rows else "")

    # ---- HTTP
    def _req(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(self.api_base + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                     headers={"authorization": self._key(), "Content-Type": "application/json"})
        try:
            with self.opener(req, timeout=30) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode()).get("message") or ""
            except Exception:  # noqa: BLE001
                msg = ""
            raise RuntimeError(f"the calling service said HTTP {e.code} {redact(str(msg))[:120]}".strip()) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise RuntimeError(f"couldn't reach the calling service ({type(e).__name__})") from None

    # ---- calls
    def task_prompt(self, goal: str) -> str:
        me = str(self.cfg.get("user_name") or "").strip() or "my user"
        return (f"You are Pakman, an AI assistant making a phone call on behalf of {me}. At the start of the call, say that you are an AI "
                f"assistant calling for {me}. Your goal: {goal.strip()}\n"
                "Be polite, brief and natural. If the exact request isn't possible, ask what alternatives they have and accept a reasonable "
                "one only if it clearly fits the goal; otherwise say you'll check and call back. Never give payment card numbers, bank details, "
                "passwords or ID numbers, and never agree to pay anything: say the person will follow up about that. If you reach voicemail, leave a "
                "short message with the request and end the call. At the end, repeat back what was agreed (date, time, names, numbers).")

    def place(self, number: str, goal: str) -> str:
        if not self.configured():
            return self.status()
        number = normalize_number(number)
        goal = str(goal or "").strip()
        if len(goal) < 5:
            raise ValueError("say what the call should achieve, e.g. 'book a table for three at 7pm tonight under Caleb'")
        now = time.time()
        self._times = [t for t in self._times if now - t < 3600]
        if len(self._times) >= int(self.cfg.get("calls.max_per_hour", 3)):
            raise ValueError("that's the limit of AI calls for this hour - try again later")
        body = {"phone_number": number, "task": self.task_prompt(goal), "wait_for_greeting": True, "record": False,
                "max_duration": int(self.cfg.get("calls.max_minutes", 6)), "language": "en",
                "summary_prompt": "In 2-3 sentences: was the goal achieved, and exactly what was agreed (date, time, names, numbers, prices)?"}
        r = self._req("POST", "/calls", body)
        if r.get("status") != "success" or not r.get("call_id"):
            raise RuntimeError("the calling service didn't start the call: " + redact(str(r.get("message") or r))[:160])
        self._times.append(now)
        rid = self.db.run("INSERT INTO ai_calls(ts,number,goal,call_id,status,summary,transcript,minutes,price) VALUES (?,?,?,?,?,?,?,?,?)",
                          (now, number, goal[:500], r["call_id"], "calling", "", "", 0, 0))
        self.app.audit.log("ai_call_started", id=rid, number=number, goal=goal[:200])
        who = re.match(r"^\(calling ([^)]+)\)", goal)
        self.live = {"id": rid, "who": who.group(1) if who else number, "started": now, "lines": []}
        threading.Thread(target=self._watch, args=(rid, r["call_id"]), daemon=True, name="pacman-aicall").start()
        return f"Calling {number} now (call #{rid}). I'll tell you what they say when the call ends."

    def check(self, rid: int) -> dict:
        row = self.db.one("SELECT * FROM ai_calls WHERE id=?", (rid,))
        if not row:
            raise ValueError(f"no AI call #{rid}")
        if row["status"] in ("done", "failed"):
            return row
        d = self._req("GET", f"/calls/{row['call_id']}")
        lines_now = [f"{'Pakman' if t.get('user') == 'assistant' else 'Them'}: {t.get('text', '')}" for t in d.get("transcripts") or []
                     if t.get("user") in ("user", "assistant")]
        if self.live and self.live.get("id") == rid:
            self.live["lines"] = [redact(x)[:200] for x in lines_now[-4:]]          # what's been said so far, if the service shares it mid-call
        if not d.get("completed"):
            return row
        lines = [f"{'Pakman' if t.get('user') == 'assistant' else 'Them'}: {t.get('text', '')}" for t in d.get("transcripts") or []
                 if t.get("user") in ("user", "assistant")]
        transcript = "\n".join(lines) or str(d.get("concatenated_transcript") or "")
        failed = bool(d.get("error_message")) or str(d.get("answered_by") or "") == "no-answer"
        summary = str(d.get("summary") or d.get("error_message") or ("No one answered." if failed else "The call ended."))
        self.db.run("UPDATE ai_calls SET status=?, summary=?, transcript=?, minutes=?, price=? WHERE id=?",
                    ("failed" if failed else "done", summary[:2000], transcript[:20000], float(d.get("call_length") or 0), float(d.get("price") or 0), rid))
        self.app.audit.log("ai_call_ended", id=rid, ok=not failed, minutes=d.get("call_length"))
        return self.db.one("SELECT * FROM ai_calls WHERE id=?", (rid,))

    def _watch(self, rid: int, call_id: str) -> None:
        end = time.time() + 60 * (int(self.cfg.get("calls.max_minutes", 6)) + 4)
        row = None
        while time.time() < end:
            time.sleep(self.poll_secs)
            try:
                row = self.check(rid)
            except Exception as e:  # noqa: BLE001
                self.app.audit.log("ai_call_poll_error", id=rid, error=str(e)[:150])
                continue
            if row["status"] in ("done", "failed"):
                break
        row = row or self.db.one("SELECT * FROM ai_calls WHERE id=?", (rid,))
        if self.live and self.live.get("id") == rid:
            self.live = None
        ok = row["status"] == "done"
        self.app.bus.publish("background_done", id=f"call{rid}", status="done" if ok else "failed",
                             prompt=f"AI call to {row['number']}: {short(row['goal'], 60)}",
                             result=(row["summary"] or "No result came back.") + (f"\n\nTranscript:\n{row['transcript'][:1200]}" if row["transcript"] else ""))

    def live_state(self) -> dict | None:
        lv = self.live
        if not lv:
            return None
        return {"who": lv["who"], "secs": int(time.time() - lv["started"]), "lines": list(lv["lines"])}

    def recent(self, n: int = 10) -> list[dict]:
        return self.db.query("SELECT id,ts,number,goal,status,summary,transcript,minutes,price FROM ai_calls ORDER BY id DESC LIMIT ?", (n,))

    def details(self, rid: int) -> str:
        row = self.check(int(rid))
        return (f"AI call #{row['id']} to {row['number']} ({row['status']}, {row['minutes'] or 0:.1f} min)\nGoal: {row['goal']}\n"
                f"Result: {row['summary'] or '(still on the call)'}" + (f"\n\nTranscript:\n{row['transcript']}" if row["transcript"] else ""))
