"""Phone bridge: talk to Pakman from your phone through a private Telegram bot you create yourself (@BotFather).

No server, no port forwarding: Pakman polls Telegram outward, like a browser. Safety design:
 * PAIRING: `pacman-ai phone pair` shows a one-time code on your PC (valid 10 minutes, single use, 5 wrong tries locks it for 15 minutes).
   Send `/pair CODE` to your bot from your phone. Only that private chat is then allowed. Everyone else is silently ignored.
 * Each paired chat is a DEVICE (id tg-<chat>) in the same list as the Wi-Fi companion (ext/companion): it shows on the Phone page
   and can be revoked there instantly. Every remote tool call is audited with that device id.
 * Messages from the phone run with source="phone" through the normal orchestrator + Guardian, with the remote policy on top
   (ext/companion/policy.py): never a shell, sandbox, admin/UAC, secret or deferred job; HIGH-risk (level 3) refused unless you
   set `phone.allow_high`; medium-risk and private/desktop actions need a fresh approval of that exact action. Approvals are
   bound to one pending request id + argument digest and expire into DENY: tap the Allow/Deny button under the question, or type
   `YES <code>` with its random code, so a stray 'ok' (or a replayed message) can't approve anything.
 * `/stop` (or "emergency stop") halts everything immediately; `/unpair` removes this chat; `/panic` = stop + unpair every phone.
   Rate limited. Replies are redacted and length-capped. Resuming after a stop is only possible at the PC.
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

from ..security.approvals import ApprovalRequest
from ..util import redact, register_secret, short
from .companion.approvals import ApprovalHub, RemoteApprover
from .companion.policy import can_approve_remotely

API = "https://api.telegram.org"
PAIR_TTL = 600
TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{20,}$")


class PhoneApprover(RemoteApprover):
    """Asks the one paired chat that sent the request, with Allow/Deny buttons bound to that exact pending action."""

    def __init__(self, bridge, chat_id):
        self.bridge, self.chat_id = bridge, chat_id
        super().__init__(bridge.hub(), f"tg-{int(chat_id)}", float(bridge.cfg.get("phone.approval_timeout", 120)), notify=self._ask)

    def _ask(self, rec: dict) -> None:
        self.bridge.ask_approval(self.chat_id, rec)

    def request(self, req: ApprovalRequest) -> bool:
        ok, why = can_approve_remotely(req.tool, req.level, self.bridge.cfg)
        if not ok:
            self.bridge.send(self.chat_id, f"Blocked: {why}.")
        res = super().request(req) if ok else False
        if ok and not res:
            self.bridge.send(self.chat_id, "Not approved: skipped.")
        return res


class PhoneBridge:
    def __init__(self, app, api_base: str = API):
        self.app, self.cfg, self.api_base = app, app.cfg, api_base.rstrip("/")
        self._pair: dict | None = None
        self._pair_fails, self._locked_until = 0, 0.0
        self._hub: ApprovalHub | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset = 0
        self._times: dict[int, list[float]] = {}
        self._busy: set = set()
        self.token = ""

    # ---- shared remote-companion pieces (devices, approvals); the bridge can also run without the LAN companion object
    def _remote(self):
        return getattr(self.app, "remote", None)

    def hub(self) -> ApprovalHub:
        r = self._remote()
        if r is not None:
            return r.approvals
        if self._hub is None:
            self._hub = ApprovalHub(self.cfg, self.app.audit, getattr(self.app, "bus", None))
        return self._hub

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

    def send(self, chat_id: int, text: str, buttons: list | None = None) -> None:
        text = redact(text)[:3500] or "(empty)"
        body = {"chat_id": chat_id, "text": text}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [buttons]}
        try:
            self._call("sendMessage", body, timeout=15)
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
        r = self._remote()
        if r is not None:
            r.store.add_telegram(chat_id)
        self.app.audit.log("phone_paired", chat=chat_id, device=f"tg-{chat_id}")
        return ("Paired. I'm Pakman. Risky actions ask you first (tap Allow, or reply 'YES <code>'). /stop halts everything, /status for a "
                "summary, /unpair removes this chat, /panic stops and unpairs every phone.\n"
                "Note: Telegram chats aren't end-to-end encrypted: no passwords here please.")

    # ---- message handling
    def _rate_ok(self, chat_id: int) -> bool:
        now = time.time()
        ts = [t for t in self._times.get(chat_id, []) if now - t < 60]
        ts.append(now)
        self._times[chat_id] = ts
        return len(ts) <= int(self.cfg.get("phone.rate_per_minute", 12))

    def ask_approval(self, chat_id: int, rec: dict) -> None:
        """The approval question, with buttons bound to this one request (id + the start of the action digest)."""
        tag = f"{rec['id']}:{rec['digest'][:16]}"
        self.send(chat_id, f"Approval needed ({rec['tool']}): {short(rec['summary'], 200)}\n"
                           f"Reply YES {rec['code']} to allow, or NO. Expires in {int(rec['expires'] - rec['created'])} s.",
                  buttons=[{"text": "Allow", "callback_data": f"ap:{tag}:y"}, {"text": "Deny", "callback_data": f"ap:{tag}:n"}])

    def _answer_button(self, cq: dict) -> None:
        cid = ((cq.get("message") or {}).get("chat") or {}).get("id")
        frm = (cq.get("from") or {}).get("id")
        chat_type = ((cq.get("message") or {}).get("chat") or {}).get("type")
        try:
            self._call("answerCallbackQuery", {"callback_query_id": str(cq.get("id", ""))}, timeout=10)
        except RuntimeError:
            pass
        if not isinstance(cid, int) or cid != frm or chat_type != "private" or cid not in self.chats():
            self.app.audit.log("phone_unknown_chat", chat=cid if isinstance(cid, int) else None, via="button")
            return
        m = re.fullmatch(r"ap:([A-Za-z0-9_-]{6,20}):([0-9a-f]{16}):([yn])", str(cq.get("data") or ""))
        if not m:
            return
        hub, dev = self.hub(), f"tg-{cid}"
        rec = next((r for r in hub.pending(dev) if r["id"] == m.group(1)), None)
        if rec is None or not rec["digest"].startswith(m.group(2)):
            self.send(cid, "That approval is no longer waiting (it expired, was answered, or was for a different action).")
            return
        ok, msg = hub.resolve(dev, rec["id"], m.group(3) == "y", rec["digest"], via="telegram-button")
        self.send(cid, ("Approved." if m.group(3) == "y" else "Denied.") if ok else f"Not applied: {msg}.")

    def handle(self, update: dict) -> None:
        if update.get("callback_query"):
            self._answer_button(update["callback_query"])
            return
        msg = update.get("message") or {}
        chat = msg.get("chat") or {}
        text = (msg.get("text") or "").strip()
        cid = chat.get("id")
        voice = msg.get("voice") if isinstance(msg.get("voice"), dict) else None
        if not (text or voice) or not isinstance(cid, int) or chat.get("type") != "private":
            return
        if voice and not text:
            self._voice_note(cid, voice)
            return
        low = text.lower()
        if low.startswith("/pair"):
            self.send(cid, self._try_pair(cid, text[5:]))
            return
        if cid not in self.chats():
            self.app.audit.log("phone_unknown_chat", chat=cid)                          # silent: don't confirm the bot exists to strangers
            return
        dev = f"tg-{cid}"
        if not self._rate_ok(cid):
            self.send(cid, "Slow down a little.")
            return
        if low in ("/stop", "stop", "emergency stop", "stop everything"):
            r = self._remote()
            if r is not None:
                r.emergency_stop(dev)
            else:
                self.app.guardian.emergency_stop(f"phone {dev}")
                self.hub().deny_all(None, "emergency stop")
            self.send(cid, "Emergency stop engaged. Everything halted. Resume at the PC.")
            return
        if low == "/unpair":
            self.send(cid, "Unpaired. This chat can't reach Pakman any more (pair again from the PC).")
            self._revoke(dev, all_devices=False)
            return
        if low == "/panic":
            self.send(cid, "Emergency stop engaged and every phone unpaired. Re-pair from the PC.")
            r = self._remote()
            (r.emergency_stop(dev) if r is not None else self.app.guardian.emergency_stop(f"phone {dev}"))
            self._revoke(dev, all_devices=True)
            return
        hub = self.hub()
        m = re.match(r"^(?:yes\s+(\d{4})|no)$", low)
        if m and hub.pending(dev):                                                       # approval replies
            rec = hub.find_by_code(dev, m.group(1)) if m.group(1) else hub.latest(dev)
            if rec is None:
                self.send(cid, "Wrong code: not approved.")
                latest = hub.latest(dev)                                                 # a wrong code burns the question
                if latest:
                    hub.resolve(dev, latest["id"], False, latest["digest"], via="telegram-wrong-code")
                return
            hub.resolve(dev, rec["id"], bool(m.group(1)), rec["digest"], via="telegram-text")
            return
        if hub.pending(dev) and re.fullmatch(r"(?:yes|y|ok|okay|sure|go|do it|approve|allow)[.!]?", low):
            self.send(cid, "To approve, tap Allow under the question or reply YES with its 4-digit code.")
            return
        if low == "/status":
            st = self.app.status_dict()
            self.send(cid, f"Pakman v{st['version']} | brain {st['active_backend']} | tasks running {st['tasks_active']} | "
                           f"approvals waiting {st['pending_approvals']} | estop {'ON' if self.app.guardian.estopped else 'off'}")
            return
        if low in ("/start", "/help"):
            self.send(cid, "Send me anything you'd tell Pakman. /status, /stop, /unpair, /panic. Risky actions ask first (Allow button or 'YES <code>').")
            return
        if self.app.guardian.estopped:
            self.send(cid, "Emergency stop is on. Resume at the PC.")
            return
        if cid in self._busy:
            self.send(cid, "Still working on your last message.")
            return
        self._busy.add(cid)
        self.app.audit.log("phone_ask", device=dev, chars=len(text))
        threading.Thread(target=self._run, args=(cid, text), daemon=True, name="pacman-phone-task").start()

    # ---- voice notes (blueprint 476): off by default; transcribed on this PC; the audio is deleted straight after
    VOICE_MAX_SECONDS, VOICE_MAX_BYTES = 120, 5 * 1024 * 1024

    def _voice_note(self, cid: int, voice: dict) -> None:
        if cid not in self.chats():
            self.app.audit.log("phone_unknown_chat", chat=cid)
            return
        dev = f"tg-{cid}"
        if not self._rate_ok(cid):
            self.send(cid, "Slow down a little.")
            return
        if not self.cfg.get("phone.voice_notes", False):
            self.send(cid, "Voice notes are off. If you want them, turn on 'Voice notes from my phone' on the Phone page: "
                           "they're turned into text on your PC and the recording is deleted straight away.")
            return
        if self.app.guardian.estopped:
            self.send(cid, "Emergency stop is on. Resume at the PC.")
            return
        try:
            secs, size = int(voice.get("duration") or 0), int(voice.get("file_size") or 0)
        except (TypeError, ValueError):
            secs, size = 0, 0
        if secs > self.VOICE_MAX_SECONDS or size > self.VOICE_MAX_BYTES:
            self.send(cid, f"That voice note is too long. Keep it under {self.VOICE_MAX_SECONDS // 60} minutes, or type it.")
            return
        if cid in self._busy:
            self.send(cid, "Still working on your last message.")
            return
        self._busy.add(cid)
        threading.Thread(target=self._voice_run, args=(cid, dev, str(voice.get("file_id") or ""), secs), daemon=True,
                         name="pacman-phone-voice").start()

    def _download_voice(self, file_id: str) -> str:
        info = self._call("getFile", {"file_id": file_id}, timeout=20).get("result") or {}
        fpath = str(info.get("file_path") or "")
        if not re.fullmatch(r"[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-]+)*\.(?:oga|ogg|opus|m4a|mp3|wav)", fpath):
            raise RuntimeError("telegram gave an unexpected file path")
        if int(info.get("file_size") or 0) > self.VOICE_MAX_BYTES:
            raise RuntimeError("voice note too large")
        import tempfile
        fd, local = tempfile.mkstemp(suffix="." + fpath.rsplit(".", 1)[1], prefix="pm-voice-")
        try:
            req = urllib.request.Request(f"{self.api_base}/file/bot{self.token}/{fpath}")
            with urllib.request.urlopen(req, timeout=30) as r, os.fdopen(fd, "wb") as out:
                left = self.VOICE_MAX_BYTES
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    left -= len(chunk)
                    if left < 0:
                        raise RuntimeError("voice note too large")
                    out.write(chunk)
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            self._remove(local)
            raise RuntimeError(f"telegram download failed: {type(e).__name__}") from None   # never the URL: it holds the token
        except RuntimeError:
            self._remove(local)
            raise
        return local

    @staticmethod
    def _remove(path: str) -> None:
        try:
            os.unlink(path)
        except OSError:
            pass

    def _transcribe(self, path: str) -> str:
        from ..interface.stt import WhisperEars, hear_file
        ears = getattr(self, "_ears", None) or WhisperEars(self.cfg)
        self._ears = ears
        if not ears.available():
            raise RuntimeError(ears.error or "speech recognition isn't available")
        return hear_file(ears, path, self.VOICE_MAX_SECONDS)

    def _voice_run(self, cid: int, dev: str, file_id: str, secs: int) -> None:
        local = ""
        try:
            local = self._download_voice(file_id)
            heard = self._transcribe(local)
        except Exception as e:  # noqa: BLE001
            self.send(cid, f"I couldn't turn that voice note into text ({short(str(e), 100)}). Try typing it.")
            self._busy.discard(cid)
            return
        finally:
            if local:
                self._remove(local)
        self.app.audit.log("phone_voice", device=dev, seconds=secs, chars=len(heard))
        if not heard:
            self.send(cid, "I couldn't make out any words in that voice note.")
            self._busy.discard(cid)
            return
        self.send(cid, f"Heard: \u201c{heard}\u201d")
        if re.fullmatch(r"(?:emergency )?stop(?: everything)?[.!]?", heard.strip().lower()):
            r = self._remote()
            (r.emergency_stop(dev) if r is not None else self.app.guardian.emergency_stop(f"phone {dev}"))
            self.send(cid, "Emergency stop engaged. Everything halted. Resume at the PC.")
            self._busy.discard(cid)
            return
        # A voice note is a request, never an approval, a command like /unpair, or a pairing code
        if self.hub().pending(dev) and re.match(r"^(?:yes|no|approve|allow|deny|ok)\b", heard.strip().lower()):
            self.send(cid, "Approvals can't be given by voice note: tap Allow or Deny under the question.")
            self._busy.discard(cid)
            return
        self.app.audit.log("phone_ask", device=dev, chars=len(heard), via="voice")
        self._run(cid, heard.lstrip("/"))

    def _revoke(self, dev: str, all_devices: bool) -> None:
        r = self._remote()
        if r is not None:
            (r.revoke_all(why=dev) if all_devices else r.revoke(dev, why=dev))
            return
        cid = int(dev[3:])
        self.cfg.set("phone.chat_ids", [] if all_devices else [c for c in self.chats() if c != cid])
        self.hub().deny_all(None if all_devices else dev, "revoked")
        self.app.audit.log("phone_revoked", device="*" if all_devices else dev, by=dev)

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
        data = self._call("getUpdates", {"offset": self._offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]}, timeout + 10)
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
                self.send(cid, f"{ev.get('title', 'Pakman')}: {ev.get('message', '')}")

    def stop(self) -> None:
        self._stop.set()
