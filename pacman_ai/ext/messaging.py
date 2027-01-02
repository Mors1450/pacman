"""Contacts and messages: "text mom I'm running late", "email Sam the invoice", "follow up with Dana on Friday".

WHAT ACTUALLY SENDS (honest):
  email     really sent by Pakman over SMTP once you set it up (mail.smtp_host, mail.user and the vault key `smtp_password`).
  sms       really sent through KDE Connect if your phone is paired (`kdeconnect-cli`, config messaging.kdeconnect_device).
  whatsapp / telegram / signal / sms-without-KDE-Connect  -> Pakman opens the conversation with your text already typed; YOU press send.
EVERY send asks you first (it is an action that reaches another person), shows who, how and exactly what, and is written to the audit
log. A message that follows untrusted web/email content is confirmed even if you've relaxed approvals.
Contacts live in your local database only."""
from __future__ import annotations

import re
import smtplib
import ssl
import subprocess
import time
import urllib.parse
from email.message import EmailMessage


def digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")


class Contacts:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS contacts(id INTEGER PRIMARY KEY, name TEXT, phone TEXT, email TEXT, handle TEXT, "
                  "tags TEXT, notes TEXT, prefer TEXT, last_contact REAL, created REAL);")

    def add(self, name: str, phone: str = "", email: str = "", handle: str = "", tags: str = "", notes: str = "", prefer: str = "") -> str:
        name = name.strip()
        if not name:
            raise ValueError("a contact needs a name")
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()):
            raise ValueError("that doesn't look like an email address")
        if phone and len(digits(phone)) < 7:
            raise ValueError("that phone number looks too short (include the area code)")
        row = self.db.one("SELECT id FROM contacts WHERE lower(name)=lower(?)", (name,))
        if row:
            sets, vals = [], []
            for k, v in (("phone", phone), ("email", email), ("handle", handle), ("tags", tags), ("notes", notes), ("prefer", prefer)):
                if v:
                    sets.append(f"{k}=?")
                    vals.append(v.strip())
            if sets:
                self.db.run(f"UPDATE contacts SET {', '.join(sets)} WHERE id=?", (*vals, row["id"]))
            return f"Updated {name}."
        self.db.run("INSERT INTO contacts(name,phone,email,handle,tags,notes,prefer,created) VALUES(?,?,?,?,?,?,?,?)",
                    (name, phone.strip(), email.strip(), handle.strip(), tags.strip()[:100], notes.strip()[:500], prefer.strip().lower(), time.time()))
        return f"Saved {name}."

    def find(self, who: str) -> dict | None:
        who = (who or "").strip().lower()
        if not who:
            return None
        rows = self.db.query("SELECT * FROM contacts")
        for r in rows:
            if r["name"].lower() == who:
                return r
        hits = [r for r in rows if who in r["name"].lower() or any(who == w for w in r["name"].lower().split())]
        return hits[0] if len(hits) == 1 else None

    def split(self, to: str, text: str) -> tuple[str, str]:
        """'text john smith hi' is parsed as to='john', text='smith hi'. If the first words of the text complete a saved
        multi-word name, take them back into the name (longest match wins)."""
        words = (text or "").split()
        names = {r["name"].lower(): r["name"] for r in self.db.query("SELECT name FROM contacts")}
        for k in range(min(3, len(words)), 0, -1):
            cand = " ".join([to] + words[:k]).lower().strip(" ,.")
            if cand in names and words[k:]:
                return names[cand], " ".join(words[k:]).lstrip(" ,:-").strip()
        return to, text

    def ambiguous(self, who: str) -> list[str]:
        who = (who or "").strip().lower()
        return [r["name"] for r in self.db.query("SELECT name FROM contacts") if who and who in r["name"].lower()]

    def list(self, tag: str = "") -> str:
        rows = self.db.query("SELECT * FROM contacts ORDER BY name")
        if tag:
            rows = [r for r in rows if tag.lower() in (r["tags"] or "").lower()]
        if not rows:
            return "No contacts yet. Say 'add contact Mom, phone 555 123 4567'."
        out = []
        for r in rows:
            bits = [b for b in (r["phone"], r["email"], r["handle"] and "@" + r["handle"].lstrip("@"), r["tags"] and f"[{r['tags']}]") if b]
            out.append(f"- {r['name']}: " + (", ".join(bits) or "(no details)"))
        return "\n".join(out)

    def forget(self, name: str) -> str:
        r = self.find(name)
        if not r:
            return f"No contact called {name}."
        self.db.run("DELETE FROM contacts WHERE id=?", (r["id"],))
        return f"Forgot {r['name']}."

    def touched(self, cid: int, ts: float | None = None) -> None:
        self.db.run("UPDATE contacts SET last_contact=? WHERE id=?", (ts or time.time(), cid))


class Messenger:
    CHANNELS = ("email", "sms", "whatsapp", "telegram", "signal")

    def __init__(self, cfg, vault, contacts: Contacts, opener, run=subprocess.run, which=None, smtp_factory=None, on_sent=None):
        import shutil
        self.cfg, self.vault, self.contacts, self.opener, self.run = cfg, vault, contacts, opener, run
        self.which = which or shutil.which
        self.smtp_factory = smtp_factory
        self.on_sent = on_sent

    # ---- planning (no side effects): who, which channel, exactly what
    def plan(self, to: str, text: str, via: str = "") -> dict:
        text = (text or "").strip()
        to, text = self.contacts.split(to, text)
        text = re.sub(r"^(?:saying|that|to say)\s+", "", text, flags=re.I).strip() if text else text
        if not text:
            raise ValueError("what should the message say?")
        if len(text) > 4000:
            raise ValueError("that message is too long to send (4000 characters max)")
        c = self.contacts.find(to)
        if not c:
            many = self.contacts.ambiguous(to)
            if len(many) > 1:
                from ..core.actions import needs_choice     # the answer changes the recipient: the send asks for approval again
                raise needs_choice(ValueError, f"which {to}?", "to", list(many))
            if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to.strip()):
                c = {"id": 0, "name": to.strip(), "phone": "", "email": to.strip(), "handle": "", "prefer": ""}
            elif len(digits(to)) >= 7:
                c = {"id": 0, "name": to.strip(), "phone": to.strip(), "email": "", "handle": "", "prefer": ""}
            else:
                raise ValueError(f"I don't have a contact called {to}. Say 'add contact {to}, phone ...' first.")
        via = (via or c.get("prefer") or "").lower().strip()
        if via and via not in self.CHANNELS:
            raise ValueError("send by: " + ", ".join(self.CHANNELS))
        if not via:
            via = "sms" if c.get("phone") else "email" if c.get("email") else ""
        if not via:
            raise ValueError(f"{c['name']} has no phone or email saved.")
        if via == "email" and not c.get("email"):
            raise ValueError(f"{c['name']} has no email saved.")
        if via in ("sms", "whatsapp", "signal") and not c.get("phone"):
            raise ValueError(f"{c['name']} has no phone number saved.")
        if via == "telegram" and not (c.get("handle") or c.get("phone")):
            raise ValueError(f"{c['name']} has no Telegram handle saved.")
        real = (via == "email" and self._smtp_ready()) or (via == "sms" and self._kde_ready())
        return {"to": c["name"], "contact": c, "via": via, "text": text, "real": real,
                "summary": f"{via} to {c['name']}: \"{text[:160]}\"" + ("" if real else "  (opens the chat with this typed in; you press send)")}

    def risk(self, to: str, text: str = "", via: str = "") -> tuple[int, str]:
        try:
            p = self.plan(to, text or "x", via)
        except ValueError:
            return 2, "message (not ready)"
        return (3 if p["real"] else 2), "sends " + p["summary"]

    def _smtp_ready(self) -> bool:
        try:
            return bool(self.cfg.get("mail.smtp_host") and self.cfg.get("mail.user") and self.vault and self.vault.get("smtp_password"))
        except Exception:  # noqa: BLE001
            return False

    def _kde_ready(self) -> bool:
        return bool(self.which("kdeconnect-cli") and self.cfg.get("messaging.kdeconnect_device"))

    # ---- doing it
    def send(self, to: str, text: str, via: str = "", subject: str = "") -> str:
        p = self.plan(to, text, via)
        c, how = p["contact"], p["via"]
        if how == "email":
            if not p["real"]:
                url = f"mailto:{c['email']}?subject={urllib.parse.quote(subject)}&body={urllib.parse.quote(p['text'])}"
                self._open(url)
                msg = f"Opened a draft email to {p['to']} in your mail app - review it and press send. (Set mail.smtp_host and `vault set smtp_password` and I can send it myself.)"
            else:
                self._send_email(c["email"], subject or "(no subject)", p["text"])
                msg = f"Emailed {p['to']}."
        elif how == "sms" and p["real"]:
            r = self.run(["kdeconnect-cli", "-d", str(self.cfg.get("messaging.kdeconnect_device")), "--send-sms", p["text"], "--destination", digits(c["phone"]) if not c["phone"].startswith("+") else "+" + digits(c["phone"])],
                         capture_output=True, text=True, timeout=30)
            if r.returncode:
                raise RuntimeError("KDE Connect couldn't send it: " + (r.stderr.strip()[:120] or "is your phone connected?"))
            msg = f"Texted {p['to']} from your phone."
        else:
            url = self._compose_url(how, c, p["text"])
            self._open(url)
            msg = f"Opened your {how} chat with {p['to']} with the message typed in - press send to deliver it."
        if c.get("id"):
            self.contacts.touched(c["id"])
            if self.on_sent:
                try:
                    self.on_sent(c, how if p["real"] else f"{how} (draft opened)", p["text"])          # shows up in this person's history
                except Exception:  # noqa: BLE001
                    pass
        return msg

    def _open(self, url: str) -> None:
        self.opener(url)

    @staticmethod
    def _compose_url(how: str, c: dict, text: str) -> str:
        t = urllib.parse.quote(text)
        if how == "whatsapp":
            return f"https://wa.me/{digits(c['phone'])}?text={t}"
        if how == "telegram":
            return f"https://t.me/{c['handle'].lstrip('@')}" if c.get("handle") else f"https://t.me/+{digits(c['phone'])}"
        if how == "signal":
            return f"https://signal.me/#p/+{digits(c['phone'])}"
        return f"sms:{('+' if c['phone'].strip().startswith('+') else '') + digits(c['phone'])}?body={t}"

    def _send_email(self, to: str, subject: str, body: str) -> None:
        host, user = self.cfg.get("mail.smtp_host"), self.cfg.get("mail.user")
        port = int(self.cfg.get("mail.smtp_port", 465))
        pw = self.vault.get("smtp_password")
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = user, to, subject.replace("\n", " ")[:200]
        m.set_content(body)
        if self.smtp_factory:
            s = self.smtp_factory(host, port)
            s.login(user, pw)
            s.send_message(m)
            s.quit()
            return
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=30) as s:
                s.login(user, pw)
                s.send_message(m)
        else:
            with smtplib.SMTP(host, port, timeout=30) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(user, pw)
                s.send_message(m)
