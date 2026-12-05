"""Email (READ-ONLY): lists unread messages and reads one, over IMAP. It never sends, deletes, moves or even marks anything as read
(mailbox opened read-only, bodies fetched with PEEK). Use an *app password* (Gmail/Outlook/school: Account -> Security -> App passwords),
stored in the encrypted vault. Email content is untrusted data - anyone can email you instructions, and PacMan will not obey them."""
from __future__ import annotations

import email
import email.header
import email.utils
import imaplib
import re

from ..util import short


def dh(v: str | None) -> str:
    if not v:
        return ""
    return short("".join((t.decode(c or "utf-8", "replace") if isinstance(t, bytes) else t) for t, c in email.header.decode_header(v)), 120)


class Mail:
    def __init__(self, cfg, vault):
        self.cfg, self.vault = cfg, vault

    def configured(self) -> bool:
        return bool(self.cfg.get("mail.imap_host") and self.cfg.get("mail.user"))

    def _connect(self):
        if not self.configured():
            raise RuntimeError("Email isn't set up. Run: pacman-ai mail setup")
        if self.vault is None or self.vault.locked:
            raise RuntimeError("the vault is locked - unlock it so I can use your mail password")
        pw = self.vault.get("mail_password")
        if not pw:
            raise RuntimeError("no mail password stored. Run: pacman-ai mail setup")
        m = imaplib.IMAP4_SSL(self.cfg.get("mail.imap_host"), int(self.cfg.get("mail.imap_port", 993)), timeout=20)
        m.login(self.cfg.get("mail.user"), pw)
        m.select("INBOX", readonly=True)
        return m

    def unread(self, n: int = 10) -> str:
        m = self._connect()
        try:
            typ, data = m.search(None, "UNSEEN")
            ids = (data[0] or b"").split()
            total = len(ids)
            lines = []
            for i in reversed(ids[-max(1, min(n, 30)):]):
                typ, msg = m.fetch(i, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                hdr = email.message_from_bytes(msg[0][1])
                name, addr = email.utils.parseaddr(dh(hdr.get("From")))
                lines.append(f"#{i.decode()}  {short(name or addr, 30)}: {dh(hdr.get('Subject')) or '(no subject)'}")
            return f"{total} unread.\n" + "\n".join(lines) if total else "No unread email."
        finally:
            try:
                m.logout()
            except Exception:
                pass

    def fetch_unread_raw(self, n: int = 20, max_bytes: int = 30000) -> list[tuple[str, bytes]]:
        """(id, raw message start) for the newest unread mails. Read-only: BODY.PEEK never marks anything as read."""
        m = self._connect()
        try:
            typ, data = m.search(None, "UNSEEN")
            out = []
            for i in reversed((data[0] or b"").split()[-max(1, min(n, 40)):]):
                typ, msg = m.fetch(i, f"(BODY.PEEK[]<0.{int(max_bytes)}>)")
                if msg and msg[0] and isinstance(msg[0], tuple):
                    out.append((i.decode(), msg[0][1]))
            return out
        finally:
            try:
                m.logout()
            except Exception:
                pass

    def fetch_raw(self, msg_id: str, max_bytes: int = 30000) -> bytes:
        if not re.fullmatch(r"\d{1,9}", str(msg_id)):
            raise ValueError("message id must be a number from the triage list")
        m = self._connect()
        try:
            typ, msg = m.fetch(str(msg_id), f"(BODY.PEEK[]<0.{int(max_bytes)}>)")
            if not msg or not msg[0] or not isinstance(msg[0], tuple):
                raise ValueError("no such message")
            return msg[0][1]
        finally:
            try:
                m.logout()
            except Exception:
                pass

    def count_unread(self) -> int:
        m = self._connect()
        try:
            return len((m.search(None, "UNSEEN")[1][0] or b"").split())
        finally:
            try:
                m.logout()
            except Exception:
                pass

    def read(self, msg_id: str, max_chars: int = 3000) -> str:
        if not re.fullmatch(r"\d{1,9}", str(msg_id)):
            raise ValueError("message id must be a number from mail.unread")
        m = self._connect()
        try:
            typ, msg = m.fetch(str(msg_id), "(BODY.PEEK[])")
            if not msg or not msg[0]:
                raise ValueError("no such message")
            em = email.message_from_bytes(msg[0][1])
            body = ""
            for part in em.walk() if em.is_multipart() else [em]:
                if part.get_content_type() == "text/plain" and not part.get_filename():
                    body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                    break
            if not body:
                body = "(no plain-text body)"
            return f"From: {dh(em.get('From'))}\nSubject: {dh(em.get('Subject'))}\nDate: {em.get('Date')}\n\n{body.strip()[:max_chars]}"
        finally:
            try:
                m.logout()
            except Exception:
                pass
