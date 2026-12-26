"""Email over standard IMAP (read, through the existing read-only reader) and SMTP (send), for any provider that offers app passwords
(Gmail, Outlook.com, Yahoo, iCloud, most school/work mail).

What you provide: mail.imap_host, mail.user (the existing `pacman-ai mail setup`), mail.smtp_host (e.g. smtp.gmail.com) and optionally
mail.smtp_port (465 = implicit TLS, the default; 587 = STARTTLS). The app password lives in the vault as `mail_password`.
Reading never changes the mailbox. Sending needs the `mail.send` scope granted in Pakman and your approval each time, with the exact
recipients and text shown. TLS certificates are always verified; plain-text SMTP is refused."""
from __future__ import annotations

import email.message
import email.utils
import re
import smtplib
import ssl

from ...util import short
from .base import Connector, ConnectorError, Scope
from .microsoft import addresses

HOST_RE = re.compile(r"^[A-Za-z0-9.-]{3,253}$")


class MailSMTP(Connector):
    id, title, kind = "mail", "Email (IMAP/SMTP app password)", "mail"
    hosts = ()
    vault_keys = ("mail_password",)
    scopes = (
        Scope("mail.read", "read unread mail over IMAP (read-only: nothing is marked read, moved or deleted)"),
        Scope("mail.send", "send email over SMTP as you (asks you every time, with a preview)", write=True),
    )
    setup_help = ("Create an app password with your mail provider, run `pacman-ai mail setup` (IMAP host, address, password into the vault), "
                  "then set mail.smtp_host (e.g. smtp.gmail.com, smtp-mail.outlook.com) to allow sending.")

    smtp_ssl = smtplib.SMTP_SSL          # replaceable in unit tests
    smtp_plain = smtplib.SMTP

    def __init__(self, manager):
        super().__init__(manager)
        from ...computer.mailreader import Mail
        self.reader = Mail(self.cfg, self.vault)

    def configured(self) -> bool:
        try:
            return self.reader.configured() and self.vault is not None and not self.vault.locked and bool(self.vault.get("mail_password"))
        except Exception:  # noqa: BLE001
            return False

    def can_send(self) -> bool:
        return self.configured() and bool(self.cfg.get("mail.smtp_host")) and "mail.send" in self.granted()

    def check(self) -> str:
        try:
            n = self.reader.count_unread()
        except RuntimeError as e:
            raise ConnectorError(str(e), "needs_setup") from None
        except Exception as e:  # noqa: BLE001 - imaplib errors, socket errors
            kind = "auth" if "auth" in str(e).lower() or "login" in str(e).lower() else "network"
            raise ConnectorError(f"IMAP: {type(e).__name__}: {short(str(e), 120)}", kind) from None
        return f"IMAP works ({n} unread)" + ("; SMTP host set" if self.cfg.get("mail.smtp_host") else "; sending not set up (mail.smtp_host)")

    def mail_search(self, query: str = "", n: int = 10, unread: bool = True) -> list[dict]:
        self.require("mail.read")
        from ...intel.mailtriage import parse_message
        out = []
        q = (query or "").lower()
        for mid, raw in self.reader.fetch_unread_raw(max(1, min(int(n) * (3 if q else 1), 40))):
            m = parse_message(raw, mid)
            if q and q not in (m["subject"] + " " + m["addr"] + " " + m["name"] + " " + m["body"][:2000]).lower():
                continue
            out.append({"id": mid, "from": m["addr"], "name": m["name"], "subject": short(m["subject"], 120), "received": m["date"],
                        "preview": short(m["body"], 200), "read": False})
        return out[:n]

    def send(self, to: str, subject: str, body: str) -> str:
        self.require("mail.send")
        host = str(self.cfg.get("mail.smtp_host", "") or "").strip()
        if not host or not HOST_RE.match(host):
            raise ConnectorError("sending isn't set up: set mail.smtp_host (e.g. smtp.gmail.com)", "needs_setup")
        port = int(self.cfg.get("mail.smtp_port", 465) or 465)
        user = str(self.cfg.get("mail.user", "") or "")
        pw = self.secret("mail_password")
        if not user or not pw:
            raise ConnectorError("no mail address or app password stored. Run: pacman-ai mail setup", "needs_setup")
        rec = addresses(to)
        if not rec:
            raise ConnectorError("who should it go to?", "invalid")
        em = email.message.EmailMessage()
        em["From"] = str(self.cfg.get("mail.from", "") or user)
        em["To"] = ", ".join(rec)
        em["Subject"] = re.sub(r"[\r\n]+", " ", subject or "")[:250]
        em["Date"] = email.utils.formatdate(localtime=True)
        em["Message-ID"] = email.utils.make_msgid()
        em.set_content(body or "")
        ctx = ssl.create_default_context()
        try:
            if port == 465:
                s = self.smtp_ssl(host, port, timeout=30, context=ctx)
            else:
                s = self.smtp_plain(host, port, timeout=30)
                s.ehlo()
                if not s.has_extn("starttls"):
                    s.quit()
                    raise ConnectorError(f"{host}:{port} doesn't offer encryption (STARTTLS); refusing to send your password in plain text", "invalid")
                s.starttls(context=ctx)
                s.ehlo()
            try:
                s.login(user, pw)
                refused = s.send_message(em)
            finally:
                try:
                    s.quit()
                except Exception:  # noqa: BLE001
                    pass
        except smtplib.SMTPAuthenticationError:
            raise ConnectorError("the mail server rejected the app password", "auth") from None
        except smtplib.SMTPRecipientsRefused as e:
            raise ConnectorError(f"the server refused every recipient: {', '.join(e.recipients)}", "http") from None
        except ConnectorError:
            raise
        except (smtplib.SMTPException, OSError) as e:
            raise ConnectorError(f"SMTP: {type(e).__name__}: {short(str(e), 120)}", "network") from None
        bad = sorted(refused or {})
        ok = [r for r in rec if r not in bad]
        msg = f"The mail server accepted the message for {', '.join(ok)} (accepted for delivery; delivery itself isn't confirmed)."
        if bad:
            msg += f" It REFUSED: {', '.join(bad)}."
        return msg
