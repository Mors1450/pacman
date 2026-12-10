"""Google Calendar and Gmail through Google's official REST APIs. Sign-in is OAuth authorization code + PKCE on a loopback address
(Google's documented flow for desktop apps; Google's device-code flow does not allow Calendar or Gmail scopes).

What you provide (one time, free): a Google Cloud project (https://console.cloud.google.com) with the Google Calendar API and Gmail API
enabled, an OAuth consent screen (External, "Testing", add yourself as a test user), and an OAuth client ID of type "Desktop app".
Google gives a desktop app a client ID and a client "secret" (Google itself says installed-app secrets are not confidential); Pakman
keeps the ID in config and the secret in the vault anyway:
    connector.setup google client_id=<...apps.googleusercontent.com> client_secret=<...>
then connector.connect google opens Google's sign-in page in your browser.

Read-only by default (calendar.readonly, gmail.readonly). Writes need the matching write scope granted in Pakman, a fresh sign-in so
Google grants it too, and your approval each time."""
from __future__ import annotations

import base64
import datetime as dt
import email.message
import re
import threading
import urllib.parse

from ...util import short
from .base import Connector, ConnectorError, Scope
from .microsoft import addresses
from .oauth import LoopbackFlow, TokenStore

CAL = "https://www.googleapis.com/calendar/v3"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
CLIENT_RE = re.compile(r"^[0-9A-Za-z\-_.]{10,200}\.apps\.googleusercontent\.com$")
ID_RE = re.compile(r"^[A-Za-z0-9_\-@.]{4,300}$")


def rfc3339(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_gtime(v: dict) -> tuple[float, bool]:
    if v.get("date"):
        d = dt.datetime.strptime(v["date"], "%Y-%m-%d")
        return d.timestamp(), True                                    # all-day: local midnight
    s = v.get("dateTime", "")
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp(), False


def gid(v: str, what: str = "id") -> str:
    v = str(v or "").strip()
    if not ID_RE.match(v):
        raise ConnectorError(f"that doesn't look like a valid {what}", "invalid")
    return urllib.parse.quote(v, safe="")


class Google(Connector):
    id, title, kind = "google", "Google (Calendar + Gmail)", "calendar"
    hosts = ("www.googleapis.com", "gmail.googleapis.com", "oauth2.googleapis.com", "accounts.google.com")
    vault_keys = ("oauth_google", "google_client_secret")
    scopes = (
        Scope("calendar.read", "read your Google Calendar", provider="https://www.googleapis.com/auth/calendar.readonly"),
        Scope("calendar.write", "create and change events, which may email invitations (asks you every time)", True,
              "https://www.googleapis.com/auth/calendar.events"),
        Scope("mail.read", "read and search Gmail", provider="https://www.googleapis.com/auth/gmail.readonly"),
        Scope("mail.write", "save drafts and move mail to Trash (asks before trashing)", True, "https://www.googleapis.com/auth/gmail.modify"),
        Scope("mail.send", "send email as you (asks you every time, with a preview)", True, "https://www.googleapis.com/auth/gmail.send"),
    )
    setup_help = ("Create a Google Cloud project, enable the Calendar and Gmail APIs, set up the OAuth consent screen (Testing, add yourself), "
                  "create an OAuth client of type 'Desktop app', then: connector.setup google client_id=<id> client_secret=<secret>, "
                  "then connector.connect google.")

    def __init__(self, manager):
        super().__init__(manager)
        self.tokens = TokenStore(self, "oauth_google", TOKEN, self.client_id, self._client_secret)
        self.signin: dict | None = None

    def client_id(self) -> str:
        return str(self.setting("client_id", "") or "").strip()

    def _client_secret(self) -> str:
        try:
            return self.secret("google_client_secret")
        except ConnectorError:
            return ""

    def configured(self) -> bool:
        return bool(self.client_id()) and self.tokens.present()

    def setup(self, client_id: str = "", client_secret: str = "") -> str:
        if client_id:
            if not CLIENT_RE.match(client_id.strip()):
                raise ConnectorError("a Google client ID ends with .apps.googleusercontent.com", "invalid")
            self.cfg.set("connectors.google.client_id", client_id.strip())
        if client_secret:
            if self.vault is None or self.vault.locked:
                raise ConnectorError("unlock the vault first - the client secret is stored there", "locked")
            self.vault.set("google_client_secret", client_secret.strip())
        return "Saved. Now run: connector.connect google"

    def provider_scope(self) -> str:
        g = self.granted()
        return " ".join(["openid", "email"] + [s.provider for s in self.scopes if s.name in g and s.provider])

    def connect(self, open_url=None, notify=None, wait: bool = False, timeout: float = 300) -> str:
        if not self.client_id():
            raise ConnectorError("Google needs an OAuth client first. " + self.setup_help, "needs_setup")
        if self.vault is None or self.vault.locked:
            raise ConnectorError("unlock the vault first - the sign-in is stored there", "locked")
        flow = LoopbackFlow(self.http, AUTH, TOKEN, self.client_id(), self.provider_scope(), self._client_secret(),
                            extra_auth={"access_type": "offline", "prompt": "consent"})
        url = flow.start()
        stop = threading.Event()
        self.signin = {"url": url, "state": "waiting", "stop": stop, "flow": flow}

        def finish():
            try:
                code = flow.wait(timeout, stop)
                self.tokens.save(flow.exchange(code))
                self.signin["state"] = "connected"
                self.m.record(self.id, "connect", self.provider_scope(), True)
                msg = "Google is connected."
            except ConnectorError as e:
                self.signin["state"] = f"failed: {e}"
                self.m.record(self.id, "connect", "", False, str(e))
                msg = f"Google sign-in didn't finish: {e}"
            if notify:
                notify("Pakman", msg)

        t = threading.Thread(target=finish, name="google-signin", daemon=True)
        t.start()
        if open_url:
            try:
                open_url(url)
            except Exception:  # noqa: BLE001
                pass
        if wait:
            t.join(timeout + 5)
            return self.signin["state"]
        return f"Opening Google's sign-in page in your browser. Pakman asks only for: {self.provider_scope()}. I'll tell you when it's connected."

    def _h(self, extra: dict | None = None) -> dict:
        return {"Authorization": "Bearer " + self.tokens.access_token(), **(extra or {})}

    def check(self) -> str:
        g = self.granted()
        if "calendar.read" in g:
            r = self.http.request("GET", f"{CAL}/users/me/calendarList", headers=self._h(), params={"maxResults": 1}).json()
            return f"calendar reachable ({len(r.get('items', []))}+ calendars)"
        if "mail.read" in g:
            p = self.http.request("GET", f"{GMAIL}/profile", headers=self._h()).json()
            return f"signed in as {p.get('emailAddress', '?')}"
        return "signed in (no read scope granted to check with)"

    def revoke_remote(self) -> str:
        if self.signin and self.signin.get("stop"):
            self.signin["stop"].set()
        try:
            t = self.tokens.load()
        except ConnectorError:
            return ""
        if t is None:
            return ""
        tok = t.refresh_token or t.access_token
        self.http.request("POST", REVOKE, headers={"Content-Type": "application/x-www-form-urlencoded"},
                          data=urllib.parse.urlencode({"token": tok}).encode(), retry=False, ok=(200,))
        return "Google revoked Pakman's access."

    # ---- calendar
    def events(self, lo: float, hi: float, calendar: str = "primary") -> list[dict]:
        self.require("calendar.read")
        r = self.http.request("GET", f"{CAL}/calendars/{gid(calendar, 'calendar')}/events", headers=self._h(), etag=True,
                              params={"timeMin": rfc3339(lo), "timeMax": rfc3339(hi), "singleEvents": "true", "orderBy": "startTime",
                                      "maxResults": 250}).json()
        out = []
        for e in r.get("items", []):
            if e.get("status") == "cancelled":
                continue
            try:
                s, allday = parse_gtime(e.get("start") or {})
                en, _ = parse_gtime(e.get("end") or {})
            except ValueError:
                continue
            out.append({"start": s, "end": en, "allday": allday, "summary": short(e.get("summary") or "(no title)", 120),
                        "location": short(e.get("location") or "", 80), "uid": "g:" + str(e.get("id", ""))[-40:], "id": e.get("id"),
                        "calendar": "google", "attendees": len(e.get("attendees") or [])})
        return out

    def create_event(self, title: str, start: float, end: float, location: str = "", attendees: str = "", body: str = "") -> str:
        self.require("calendar.write")
        if end <= start:
            raise ConnectorError("the event must end after it starts", "invalid")
        ev = {"summary": (title or "").strip()[:250] or "(no title)", "start": {"dateTime": rfc3339(start)}, "end": {"dateTime": rfc3339(end)}}
        if location:
            ev["location"] = location[:200]
        if body:
            ev["description"] = body[:5000]
        att = addresses(attendees) if attendees else []
        if att:
            ev["attendees"] = [{"email": a} for a in att]
        r = self.http.request("POST", f"{CAL}/calendars/primary/events", headers=self._h(), json_body=ev,
                              params={"sendUpdates": "all" if att else "none"}).json()
        chk = self.http.request("GET", f"{CAL}/calendars/primary/events/{gid(r.get('id'), 'event id')}", headers=self._h()).json()
        if chk.get("summary") != ev["summary"] or abs(parse_gtime(chk.get("start") or {})[0] - start) > 60:
            raise ConnectorError("Google accepted the event but reading it back didn't match", "http")
        return f"Created '{ev['summary']}' in Google Calendar" + (f" and Google emailed invitations to {', '.join(att)}" if att else "") + "."

    def update_event(self, event_id: str, fields: dict) -> str:
        self.require("calendar.write")
        patch = {}
        if fields.get("title"):
            patch["summary"] = str(fields["title"])[:250]
        if fields.get("start"):
            patch["start"] = {"dateTime": rfc3339(float(fields["start"]))}
        if fields.get("end"):
            patch["end"] = {"dateTime": rfc3339(float(fields["end"]))}
        if fields.get("location"):
            patch["location"] = str(fields["location"])[:200]
        if not patch:
            raise ConnectorError("nothing to change", "invalid")
        eid = gid(event_id, "event id")
        self.http.request("PATCH", f"{CAL}/calendars/primary/events/{eid}", headers=self._h(), json_body=patch, params={"sendUpdates": "all"})
        chk = self.http.request("GET", f"{CAL}/calendars/primary/events/{eid}", headers=self._h()).json()
        if "summary" in patch and chk.get("summary") != patch["summary"]:
            raise ConnectorError("Google accepted the change but reading it back didn't match", "http")
        return f"Updated the Google Calendar event ({', '.join(patch)})."

    # ---- gmail
    def mail_search(self, query: str = "", n: int = 10, unread: bool = False) -> list[dict]:
        self.require("mail.read")
        q = re.sub(r"[\r\n]", " ", query or "")[:200]
        if unread:
            q = (q + " is:unread in:inbox").strip()
        r = self.http.request("GET", f"{GMAIL}/messages", headers=self._h(), params={"q": q or "in:inbox", "maxResults": max(1, min(int(n), 25))}).json()
        out = []
        for m in r.get("messages", []):
            d = self.http.request("GET", f"{GMAIL}/messages/{gid(m.get('id'), 'message id')}", headers=self._h(), etag=True,
                                  params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]}).json()
            h = {x.get("name", "").lower(): x.get("value", "") for x in (d.get("payload") or {}).get("headers", [])}
            out.append({"id": d.get("id"), "from": short(h.get("from", ""), 80), "subject": short(h.get("subject") or "(no subject)", 120),
                        "received": h.get("date", ""), "preview": short(d.get("snippet") or "", 200), "read": "UNREAD" not in (d.get("labelIds") or [])})
        return out

    @staticmethod
    def _raw(to: list[str], subject: str, body: str) -> str:
        em = email.message.EmailMessage()
        em["To"] = ", ".join(to)
        em["Subject"] = re.sub(r"[\r\n]+", " ", subject or "")[:250]
        em.set_content(body or "")
        return base64.urlsafe_b64encode(bytes(em)).decode()

    def create_draft(self, to: str, subject: str, body: str) -> str:
        self.require("mail.write")
        rec = addresses(to)
        if not rec:
            raise ConnectorError("who should the draft go to?", "invalid")
        r = self.http.request("POST", f"{GMAIL}/drafts", headers=self._h(), json_body={"message": {"raw": self._raw(rec, subject, body)}}).json()
        if not r.get("id"):
            raise ConnectorError("Gmail didn't confirm the draft", "http")
        return r["id"]

    def send(self, to: str, subject: str, body: str) -> str:
        self.require("mail.send")
        rec = addresses(to)
        if not rec:
            raise ConnectorError("who should it go to?", "invalid")
        r = self.http.request("POST", f"{GMAIL}/messages/send", headers=self._h(), json_body={"raw": self._raw(rec, subject, body)}).json()
        if "SENT" not in (r.get("labelIds") or []):
            raise ConnectorError("Gmail didn't confirm the message was sent", "http")
        return f"Gmail sent it to {', '.join(rec)} (it is in your Sent folder)."

    def send_draft(self, draft_id: str) -> str:
        self.require("mail.send")
        r = self.http.request("POST", f"{GMAIL}/drafts/send", headers=self._h(), json_body={"id": str(draft_id)}).json()
        if "SENT" not in (r.get("labelIds") or []):
            raise ConnectorError("Gmail didn't confirm the message was sent", "http")
        return f"Gmail sent it (message {short(r.get('id', ''), 20)})."

    def trash(self, message_id: str) -> str:
        self.require("mail.write")
        r = self.http.request("POST", f"{GMAIL}/messages/{gid(message_id, 'message id')}/trash", headers=self._h()).json()
        if "TRASH" not in (r.get("labelIds") or []):
            raise ConnectorError("Gmail answered but the message isn't in Trash", "http")
        return "Moved to Trash (recoverable for 30 days)."
