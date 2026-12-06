"""Phone bridge: talk to PacMan from your phone through a private Telegram bot you create yourself (@BotFather).

No server, no port forwarding: PacMan polls Telegram outward, like a browser. Safety design:
 * PAIRING: `pacman-ai phone pair` shows a one-time code on your PC (valid 10 minutes, single use, 5 wrong tries locks it for 15 minutes).
   Send `/pair CODE` to your bot from your phone. Only that private chat is then allowed. Everyone else is silently ignored.
 * Messages from the phone run with source="phone": they NEVER go through private-talk mode, and HIGH-risk actions (level 3) are
   refused unless you set `phone.allow_high`. Medium-risk (level 2) actions are approved by typing `YES <code>` with a fresh random
   code from the question, so a stray 'ok' (or a replayed message) can't approve anything. Unanswered requests expire into DENY.
 * `/stop` (or "emergency stop") halts everything immediately. Rate limited. Replies are redacted and length-capped.
 * Honest limit: Telegram chats are NOT end-to-end encrypted. Don't send passwords or anything you wouldn't put in a cloud chat.
   The bot token is a secret (kept in the vault or the PACMAN_TELEGRAM_TOKEN environment variable)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ..security.approvals import ApprovalRequest, Approver
from ..util import redact, register_secret, short

API = "https://api.telegram.org"
PAIR_TTL = 600
TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{20,}$")


class PhoneApprover(Approver):
    """Asks on the phone. Level 3 refused unless allowed; level 2 needs `YES <code>` typed back."""

    def __init__(self, bridge, chat_id):
        self.bridge, self.chat_id = bridge, chat_id

    def request(self, req: ApprovalRequest) -> bool:
        b = self.bridge
        if req.level >= 3 and not b.cfg.get("phone.allow_high", False):
            b.send(self.chat_id, f"Blocked: '{req.tool}' is high-risk and not allowed from the phone. Do it at the PC.")
            return False
        code = f"{secrets.randbelow(9000) + 1000}"
        ev = threading.Event()
        b._pending[self.chat_id] = {"code": code, "event": ev, "ok": False, "ts": time.time()}
        b.send(self.chat_id, f"Approval needed ({req.tool}): {short(req.summary, 200)}\nReply YES {code} to allow, or NO.")
        ev.wait(float(b.cfg.get("phone.approval_timeout", 120)))
        res = b._pending.pop(self.chat_id, {}).get("ok", False)
        if not res:
            b.send(self.chat_id, "Not approved: skipped.")
        return bool(res)


class PhoneBridge:
    def __init__(self, app, api_base: str = API):
        self.app, self.cfg, self.api_base = app, app.cfg, api_base.rstrip("/")
        self._pair: dict | None = None
        self._pair_fails, self._locked_until = 0, 0.0
        self._pending: dict = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset = 0
        self._times: dict[int, list[float]] = {}
        self._busy: set = set()
        self.token = ""

    # ---- config
    def _get_token(self) -> str:
        tok = os.environ.get("PACMAN_TELEGRAM_TOKEN", "")
        if not tok:
            try:
                tok = self.app.vault.get("telegram_bot_token") or ""
            except Exception:  # noqa: BLE001 - vault locked/absent
                tok = ""
        if tok:
            register_secret(tok)
        return tok.strip()

    def configured(self) -> bool:
        return bool(TOKEN_RE.match(self._get_token()))

    def chats(self) -> list[int]:
        return [int(x) for x in (self.cfg.get("phone.chat_ids") or [])]

    # ---- telegram I/O
    def _call(self, method: str, params: dict, timeout: float = 35) -> dict:
        url = f"{self.api_base}/bot{self.token}/{method}"
        req = urllib.request.Request(url, data=json.dumps(params).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"telegram HTTP {e.code}") from None                     # never include the URL (it holds the token)
        except (urllib.error.URLError, OSError, ValueError, TimeoutError) as e:
            raise RuntimeError(f"telegram connection failed: {type(e).__name__}") from None

    def send(self, chat_id: int, text: str) -> None:
        text = redact(text)[:3500] or "(empty)"
        try:
            self._call("sendMessage", {"chat_id": chat_id, "text": text}, timeout=15)
        except RuntimeError as e:
            self.app.audit.log("phone_send_failed", error=str(e))

    # ---- pairing
    # The code is created by `pacman-ai phone pair` in one process and checked by the running bridge in another,
    # so only a HASH of it is kept on disk (0600, expires in 10 minutes, deleted on use).
    @staticmethod
    def _hash(code: str) -> str:
        return hashlib.sha256(code.strip().upper().encode()).hexdigest()

    def _pair_path(self):
        from .. import paths
        return paths.file("phone_pair.json")

    def _save_pair(self, p: dict | None) -> None:
        path = self._pair_path()
        if p is None:
            path.unlink(missing_ok=True)
            return
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(p, f)

    def _load_pair(self) -> dict | None:
        try:
            return json.loads(self._pair_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def new_pair_code(self) -> str:
        if time.time() < self._locked_until or time.time() < (self._load_lock() or 0):
            raise RuntimeError("pairing is locked after too many wrong codes; wait a few minutes")
        code = secrets.token_hex(3).upper()
        self._save_pair({"hash": self._hash(code), "expires": time.time() + PAIR_TTL})
        self._pair_fails = 0
        return code

    def _load_lock(self) -> float:
        p = self._load_pair() or {}
        return float(p.get("locked_until", 0))

    def _try_pair(self, chat_id: int, given: str) -> str:
        if time.time() < self._locked_until or time.time() < self._load_lock():
            return "Pairing is locked. Try later."
        p = self._load_pair()
        if not p or "hash" not in p or time.time() > p.get("expires", 0):
            return "No pairing is open. On your PC run: pacman-ai phone pair"
        if not hmac.compare_digest(self._hash(given).encode(), p["hash"].encode()):
            self._pair_fails += 1
            if self._pair_fails >= 5:
                self._locked_until = time.time() + 900
                self._save_pair({"locked_until": self._locked_until})
                self.app.audit.log("phone_pair_locked")
            return "That code is wrong."
        self._save_pair(None)                                                           # single use
        ids = sorted(set(self.chats()) | {chat_id})
        self.cfg.set("phone.chat_ids", ids)
        self.app.audit.log("phone_paired", chat=chat_id)
        return ("Paired. I'm PacMan. Risky actions will ask you to reply 'YES <code>'. Send /stop to halt everything, /status for a summary.\n"
                "Note: Telegram chats aren't end-to-end encrypted: no passwords here please.")

    # ---- message handling
    def _rate_ok(self, chat_id: int) -> bool:
        now = time.time()
        ts = [t for t in self._times.get(chat_id, []) if now - t < 60]
        ts.append(now)
        self._times[chat_id] = ts
        return len(ts) <= int(self.cfg.get("phone.rate_per_minute", 12))

    def handle(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat = msg.get("chat") or {}
        text = (msg.get("text") or "").strip()
        cid = chat.get("id")
        if not text or not isinstance(cid, int) or chat.get("type") != "private":
            return
        low = text.lower()
        if low.startswith("/pair"):
            self.send(cid, self._try_pair(cid, text[5:]))
            return
        if cid not in self.chats():
            self.app.audit.log("phone_unknown_chat", chat=cid)                          # silent: don't confirm the bot exists to strangers
            return
        if not self._rate_ok(cid):
            self.send(cid, "Slow down a little.")
            return
        if low in ("/stop", "stop", "emergency stop", "stop everything"):
            self.app.guardian.emergency_stop("phone")
            self.send(cid, "Emergency stop engaged. Everything halted. Resume at the PC.")
            return
        pend = self._pending.get(cid)
        if pend and re.match(r"^(?:yes\s+\d{4}|no)$", low):                             # approval replies
            if low == "no":
                pend["ok"] = False
            else:
                pend["ok"] = hmac.compare_digest(low.split()[1].encode(), pend["code"].encode())
                if not pend["ok"]:
                    self.send(cid, "Wrong code: not approved.")
            pend["event"].set()
            return
        if low == "/status":
            st = self.app.status_dict()
            self.send(cid, f"PacMan v{st['version']} | brain {st['active_backend']} | tasks running {st['tasks_active']} | "
                           f"approvals waiting {st['pending_approvals']} | estop {'ON' if self.app.guardian.estopped else 'off'}")
            return
        if low in ("/start", "/help"):
            self.send(cid, "Send me anything you'd tell PacMan. /status, /stop. Risky actions ask for 'YES <code>'.")
            return
        if cid in self._busy:
            self.send(cid, "Still working on your last message.")
            return
        self._busy.add(cid)
        threading.Thread(target=self._run, args=(cid, text), daemon=True, name="pacman-phone-task").start()

    def _run(self, cid: int, text: str) -> None:
        try:
            self.send(cid, "On it.") if self.cfg.get("phone.ack", False) else None
            res = self.app.ask(text, approver=PhoneApprover(self, cid), source="phone")
            self.send(cid, res.answer or "(done)")
        except Exception as e:  # noqa: BLE001
            self.send(cid, f"Something went wrong: {short(str(e), 150)}")
        finally:
            self._busy.discard(cid)

    # ---- polling loop
    def poll_once(self, timeout: int = 25) -> int:
        data = self._call("getUpdates", {"offset": self._offset, "timeout": timeout, "allowed_updates": ["message"]}, timeout + 10)
        n = 0
        for u in data.get("result", []):
            self._offset = max(self._offset, int(u.get("update_id", 0)) + 1)
            try:
                self.handle(u)
            except Exception as e:  # noqa: BLE001
                self.app.audit.log("phone_handle_error", error=short(str(e), 150))
            n += 1
        return n

    def push(self, text: str) -> int:
        """Send a message to every paired chat (your phone). Returns how many chats got it."""
        n = 0
        self.token = self.token or self._get_token()
        for cid in self.chats():
            try:
                self.send(cid, text)
                n += 1
            except RuntimeError as e:
                self.app.audit.log("phone_push_error", error=str(e))
        return n

    def maybe_daily_briefing(self, now=None) -> bool:
        """At the time you chose (phone.briefing_time, like 08:00) send the daily briefing to your phone once a day."""
        at = str(self.cfg.get("phone.briefing_time", "") or "")
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", at) or not self.chats():
            return False
        lt = time.localtime(now if now is not None else time.time())
        today = time.strftime("%Y-%m-%d", lt)
        if self.cfg.get("phone.briefing_last", "") == today or (lt.tm_hour, lt.tm_min) < (int(at[:2]), int(at[3:])):
            return False
        self.cfg.set("phone.briefing_last", today)                      # mark first: a failure must not repeat every poll
        from ..core import briefing
        self.push("Good morning. Your briefing:\n" + briefing.build(self.app)[1])
        return True

    def _loop(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            try:
                try:
                    self.maybe_daily_briefing()
                except Exception as e:  # noqa: BLE001
                    self.app.audit.log("phone_briefing_error", error=short(str(e), 150))
                self.poll_once()
                backoff = 2.0
            except RuntimeError as e:
                self.app.audit.log("phone_poll_error", error=str(e))
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 120)

    def start(self) -> bool:
        if self._thread or not self.configured():
            return False
        self.token = self._get_token()
        if self.cfg.get("phone.push_notifications", False):
            self.app.bus.subscribe(self._on_event)
        self._thread = threading.Thread(target=self._loop, name="pacman-phone", daemon=True)
        self._thread.start()
        return True

    def _on_event(self, ev: dict) -> None:
        if ev.get("kind") == "notify":
            for cid in self.chats():
                self.send(cid, f"{ev.get('title', 'PacMan')}: {ev.get('message', '')}")

    def stop(self) -> None:
        self._stop.set()
