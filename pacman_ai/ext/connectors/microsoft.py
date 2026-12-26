"""Microsoft 365 / Outlook.com through Microsoft Graph: calendar, Outlook mail and OneDrive. Sign-in is the OAuth device-code flow.

What you provide (one time, free): an app registration in the Microsoft Entra admin center (https://entra.microsoft.com >
App registrations > New registration). Supported account types: "Accounts in any organizational directory and personal Microsoft
accounts". No redirect URI and NO client secret are needed. Under Authentication turn on "Allow public client flows". Copy the
Application (client) ID into Pakman: connector.setup microsoft client_id=<id>. Then connector.connect microsoft shows a code to enter
at https://microsoft.com/devicelogin.

Pakman asks Microsoft only for the scopes you granted in Pakman (read-only by default: Calendars.Read, Mail.Read, Files.Read, plus
offline_access and User.Read). Tokens are stored in the vault. Writes (create/update events, send mail, move mail to Deleted Items,
upload files) need the matching write scope AND your approval each time."""
from __future__ import annotations

import datetime as dt
import os
import re
import threading
import urllib.parse

from ...util import short
from .base import Connector, ConnectorError, Scope
from .oauth import DeviceFlow, TokenStore

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
ID_RE = re.compile(r"^[A-Za-z0-9_=+/\-]{8,512}$")
TENANT_RE = re.compile(r"^[A-Za-z0-9.\-]{2,64}$")
CLIENT_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
MAX_UPLOAD = 4 * 1024 * 1024                    # Graph "simple upload" limit


def graph_time(v: dict | None) -> float:
    """Graph dateTimeTimeZone (we ask for UTC) -> epoch."""
    s = (v or {}).get("dateTime", "")[:19]
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc).timestamp()


def utc_iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def check_id(v: str, what: str = "id") -> str:
    v = str(v or "").strip()
    if not ID_RE.match(v):
        raise ConnectorError(f"that doesn't look like a valid {what}", "invalid")
    return urllib.parse.quote(v, safe="")


def drive_path(p: str) -> str:
    p = str(p or "").replace("\\", "/").strip().strip("/")
    parts = [x for x in p.split("/") if x]
    if any(x in (".", "..") or re.search(r"[\x00-\x1f:*?\"<>|]", x) for x in parts):
        raise ConnectorError("invalid OneDrive path", "invalid")
    return "/".join(urllib.parse.quote(x, safe="") for x in parts)


def addresses(text: str) -> list[str]:
    out = [a.strip() for a in re.split(r"[,;\s]+", str(text or "")) if a.strip()]
    for a in out:
        if not re.fullmatch(r"[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,}", a):
            raise ConnectorError(f"'{short(a, 60)}' isn't an email address", "invalid")
    return out[:50]


class Microsoft(Connector):
    id, title, kind = "microsoft", "Microsoft 365 / Outlook", "calendar"
    hosts = ("graph.microsoft.com", "login.microsoftonline.com")
    vault_keys = ("oauth_microsoft",)
    scopes = (
        Scope("calendar.read", "read your Outlook calendar", provider="Calendars.Read"),
        Scope("calendar.write", "create and change calendar events, which may send invitations (asks you every time)", True, "Calendars.ReadWrite"),
        Scope("mail.read", "read and search Outlook mail", provider="Mail.Read"),
        Scope("mail.write", "save drafts and move mail to Deleted Items (asks before deleting)", True, "Mail.ReadWrite"),
        Scope("mail.send", "send email as you (asks you every time, with a preview)", True, "Mail.Send"),
        Scope("files.read", "list and search your OneDrive", provider="Files.Read"),
        Scope("files.write", "upload files to your OneDrive (asks you every time)", True, "Files.ReadWrite"),
    )
    setup_help = ("Register a free app at https://entra.microsoft.com (App registrations > New; personal + work accounts; Authentication > "
                  "'Allow public client flows' = Yes; no secret needed), then: connector.setup microsoft client_id=<Application ID>, "
                  "then connector.connect microsoft.")

    def __init__(self, manager):
        super().__init__(manager)
        self.tokens = TokenStore(self, "oauth_microsoft", self._token_url, lambda: self.client_id())
        self.signin: dict | None = None

    def rate_limit(self):
        return 120, 20

    def client_id(self) -> str:
        return str(self.setting("client_id", "") or "").strip()

    def tenant(self) -> str:
        t = str(self.setting("tenant", "common") or "common").strip()
        if not TENANT_RE.match(t):
            raise ConnectorError("connectors.microsoft.tenant is not a valid tenant name", "invalid")
        return t

    def _token_url(self) -> str:
        try:
            return f"{LOGIN}/{self.tenant()}/oauth2/v2.0/token"
        except ConnectorError:
            return f"{LOGIN}/common/oauth2/v2.0/token"

    def configured(self) -> bool:
        return bool(self.client_id()) and self.tokens.present()

    def setup(self, client_id: str = "", tenant: str = "") -> str:
        if client_id:
            if not CLIENT_RE.match(client_id.strip()):
                raise ConnectorError("the Application (client) ID looks like 00000000-0000-0000-0000-000000000000", "invalid")
            self.cfg.set("connectors.microsoft.client_id", client_id.strip())
        if tenant:
            if not TENANT_RE.match(tenant.strip()):
                raise ConnectorError("tenant must be common, consumers, organizations or your tenant ID/domain", "invalid")
            self.cfg.set("connectors.microsoft.tenant", tenant.strip())
        return "Saved. Now run: connector.connect microsoft"

    def provider_scope(self) -> str:
        g = self.granted()
        return " ".join(["offline_access", "User.Read"] + [s.provider for s in self.scopes if s.name in g and s.provider])

    # ---- sign-in (device code)
    def connect(self, open_url=None, notify=None, wait: bool = False) -> str:
        if not self.client_id():
            raise ConnectorError("Microsoft needs a free app registration first. " + self.setup_help, "needs_setup")
        if self.vault is None or self.vault.locked:
            raise ConnectorError("unlock the vault first - the sign-in is stored there", "locked")
        flow = DeviceFlow(self.http, f"{LOGIN}/{self.tenant()}/oauth2/v2.0/devicecode", self._token_url(), self.client_id(),
                          self.provider_scope(), sleep=self.m.sleep)
        start = flow.start()
        stop = threading.Event()
        self.signin = {"code": start["user_code"], "url": start["verification_uri"], "state": "waiting", "stop": stop}

        def finish():
            try:
                t = flow.poll(start, stop)
                self.tokens.save(t)
                self.signin["state"] = "connected"
                self.m.record(self.id, "connect", self.provider_scope(), True)
                msg = "Microsoft is connected."
            except ConnectorError as e:
                self.signin["state"] = f"failed: {e}"
                self.m.record(self.id, "connect", "", False, str(e))
                msg = f"Microsoft sign-in didn't finish: {e}"
            if notify:
                notify("Pakman", msg)

        if wait:
            finish()
        else:
            threading.Thread(target=finish, name="ms-signin", daemon=True).start()
        if open_url:
            try:
                open_url(start["verification_uri"])
            except Exception:  # noqa: BLE001
                pass
        return (f"Open {start['verification_uri']} and enter the code {start['user_code']} (valid {start['expires_in'] // 60} minutes). "
                f"Pakman will ask Microsoft for: {self.provider_scope()}. I'll tell you when it's connected.")

    def _h(self, extra: dict | None = None) -> dict:
        return {"Authorization": "Bearer " + self.tokens.access_token(), **(extra or {})}

    def get(self, path: str, params: dict | None = None, headers: dict | None = None):
        return self.http.request("GET", GRAPH + path, headers=self._h(headers), params=params)

    def check(self) -> str:
        me = self.get("/me", {"$select": "displayName,userPrincipalName"}).json()
        return f"signed in as {me.get('userPrincipalName') or me.get('displayName') or '?'}"

    def revoke_remote(self) -> str:
        if self.signin and self.signin.get("stop"):
            self.signin["stop"].set()
        return ("Pakman's tokens are deleted. To also remove the app's consent: https://account.live.com/consent/Manage (personal) or "
                "https://myapps.microsoft.com (work/school).")

    # ---- calendar
    def events(self, lo: float, hi: float) -> list[dict]:
        self.require("calendar.read")
        r = self.get("/me/calendarView", {"startDateTime": utc_iso(lo) + "Z", "endDateTime": utc_iso(hi) + "Z", "$top": 100,
                                          "$select": "id,subject,start,end,location,isAllDay,isCancelled,attendees,organizer",
                                          "$orderby": "start/dateTime"}, headers={"Prefer": 'outlook.timezone="UTC"'}).json()
        out = []
        for e in r.get("value", []):
            if e.get("isCancelled"):
                continue
            try:
                s, en = graph_time(e.get("start")), graph_time(e.get("end"))
            except ValueError:
                continue
            allday = bool(e.get("isAllDay"))
            if allday:                                   # all-day events are dates, not instants: local midnight
                d = dt.datetime.fromtimestamp(s, dt.timezone.utc).date()
                s = dt.datetime(d.year, d.month, d.day).timestamp()
                en = s + 86400 * max(1, round((graph_time(e.get("end")) - graph_time(e.get("start"))) / 86400))
            out.append({"start": s, "end": en, "allday": allday, "summary": short(e.get("subject") or "(no title)", 120),
                        "location": short((e.get("location") or {}).get("displayName") or "", 80), "uid": "ms:" + str(e.get("id", ""))[-40:],
                        "id": e.get("id"), "calendar": "outlook", "attendees": len(e.get("attendees") or [])})
        return out

    def create_event(self, title: str, start: float, end: float, location: str = "", attendees: str = "", body: str = "") -> str:
        self.require("calendar.write")
        if end <= start:
            raise ConnectorError("the event must end after it starts", "invalid")
        ev = {"subject": (title or "").strip()[:250] or "(no title)", "start": {"dateTime": utc_iso(start), "timeZone": "UTC"},
              "end": {"dateTime": utc_iso(end), "timeZone": "UTC"}}
        if location:
            ev["location"] = {"displayName": location[:200]}
        if body:
            ev["body"] = {"contentType": "text", "content": body[:5000]}
        att = addresses(attendees) if attendees else []
        if att:
            ev["attendees"] = [{"emailAddress": {"address": a}, "type": "required"} for a in att]
        r = self.http.request("POST", GRAPH + "/me/events", headers=self._h(), json_body=ev).json()
        eid = r.get("id")
        chk = self.get(f"/me/events/{check_id(eid, 'event id')}", {"$select": "subject,start"}, headers={"Prefer": 'outlook.timezone="UTC"'}).json()
        if chk.get("subject") != ev["subject"] or abs(graph_time(chk.get("start")) - start) > 60:
            raise ConnectorError("Outlook accepted the event but reading it back didn't match", "http")
        return f"Created '{ev['subject']}' in Outlook" + (f" and Outlook sent invitations to {', '.join(att)}" if att else "") + "."

    def update_event(self, event_id: str, fields: dict) -> str:
        self.require("calendar.write")
        patch = {}
        if fields.get("title"):
            patch["subject"] = str(fields["title"])[:250]
        if fields.get("start"):
            patch["start"] = {"dateTime": utc_iso(float(fields["start"])), "timeZone": "UTC"}
        if fields.get("end"):
            patch["end"] = {"dateTime": utc_iso(float(fields["end"])), "timeZone": "UTC"}
        if fields.get("location"):
            patch["location"] = {"displayName": str(fields["location"])[:200]}
        if not patch:
            raise ConnectorError("nothing to change", "invalid")
        eid = check_id(event_id, "event id")
        self.http.request("PATCH", f"{GRAPH}/me/events/{eid}", headers=self._h(), json_body=patch)
        chk = self.get(f"/me/events/{eid}", {"$select": "subject,start,end"}, headers={"Prefer": 'outlook.timezone="UTC"'}).json()
        if "subject" in patch and chk.get("subject") != patch["subject"]:
            raise ConnectorError("Outlook accepted the change but reading it back didn't match", "http")
        return f"Updated the Outlook event ({', '.join(patch)})."

    # ---- mail
    @staticmethod
    def _msg(m: dict) -> dict:
        frm = ((m.get("from") or {}).get("emailAddress") or {})
        return {"id": m.get("id"), "from": frm.get("address", ""), "name": frm.get("name", ""), "subject": short(m.get("subject") or "(no subject)", 120),
                "received": m.get("receivedDateTime", ""), "preview": short(m.get("bodyPreview") or "", 200), "read": m.get("isRead")}

    def mail_search(self, query: str = "", n: int = 10, unread: bool = False) -> list[dict]:
        self.require("mail.read")
        sel = {"$select": "id,subject,from,receivedDateTime,bodyPreview,isRead", "$top": max(1, min(int(n), 50))}
        if unread or not query:
            r = self.get("/me/mailFolders/inbox/messages", {**sel, "$filter": "isRead eq false" if unread else None})
        else:
            q = re.sub(r'["\\\r\n]', " ", query)[:200]
            r = self.get("/me/messages", {**sel, "$search": f'"{q}"'})
        return [self._msg(m) for m in r.json().get("value", [])]

    def create_draft(self, to: str, subject: str, body: str) -> str:
        self.require("mail.write")
        rec = addresses(to)
        if not rec:
            raise ConnectorError("who should the draft go to?", "invalid")
        r = self.http.request("POST", GRAPH + "/me/messages", headers=self._h(), json_body={
            "subject": (subject or "")[:250], "body": {"contentType": "text", "content": (body or "")[:50000]},
            "toRecipients": [{"emailAddress": {"address": a}} for a in rec]}).json()
        if not r.get("id") or not r.get("isDraft", True):
            raise ConnectorError("Outlook didn't confirm the draft", "http")
        return r["id"]

    def send(self, to: str, subject: str, body: str) -> str:
        self.require("mail.send")
        rec = addresses(to)
        if not rec:
            raise ConnectorError("who should it go to?", "invalid")
        r = self.http.request("POST", GRAPH + "/me/sendMail", headers=self._h(), ok=(202,), json_body={
            "message": {"subject": re.sub(r"[\r\n]+", " ", subject or "")[:250], "body": {"contentType": "text", "content": (body or "")[:50000]},
                        "toRecipients": [{"emailAddress": {"address": a}} for a in rec]}, "saveToSentItems": True})
        return f"Outlook accepted the message to {', '.join(rec)} for delivery (HTTP {r.status}; a copy goes to Sent Items)."

    def send_draft(self, draft_id: str) -> str:
        self.require("mail.send")
        r = self.http.request("POST", f"{GRAPH}/me/messages/{check_id(draft_id, 'draft id')}/send", headers=self._h(), ok=(202, 200, 204))
        return f"Outlook accepted the message for delivery (HTTP {r.status})."

    def trash(self, message_id: str) -> str:
        self.require("mail.write")
        r = self.http.request("POST", f"{GRAPH}/me/messages/{check_id(message_id, 'message id')}/move", headers=self._h(),
                              json_body={"destinationId": "deleteditems"}).json()
        folder = self.get("/me/mailFolders/deleteditems", {"$select": "id"}).json().get("id")
        if not folder or r.get("parentFolderId") != folder:
            raise ConnectorError("Outlook answered but the message isn't in Deleted Items", "http")
        return "Moved to Deleted Items (recoverable from there)."

    # ---- OneDrive
    def drive_list(self, path: str = "", n: int = 50) -> list[dict]:
        self.require("files.read")
        p = drive_path(path)
        url = "/me/drive/root/children" if not p else f"/me/drive/root:/{p}:/children"
        r = self.get(url, {"$top": max(1, min(int(n), 200)), "$select": "name,size,folder,file,lastModifiedDateTime,webUrl"}).json()
        return [{"name": i.get("name"), "folder": "folder" in i, "size": i.get("size"), "modified": i.get("lastModifiedDateTime")} for i in r.get("value", [])]

    def drive_search(self, query: str, n: int = 25) -> list[dict]:
        self.require("files.read")
        q = str(query or "").replace("'", "''")[:200]
        if not q.strip():
            raise ConnectorError("what should I search for?", "invalid")
        r = self.get(f"/me/drive/root/search(q='{urllib.parse.quote(q, safe='')}')", {"$top": max(1, min(int(n), 100)),
                                                                                       "$select": "name,size,folder,parentReference,webUrl"}).json()
        return [{"name": i.get("name"), "folder": "folder" in i, "size": i.get("size"),
                 "where": ((i.get("parentReference") or {}).get("path") or "").replace("/drive/root:", "") or "/"} for i in r.get("value", [])]

    def drive_upload(self, local: str, remote: str) -> str:
        self.require("files.write")
        lp = os.path.realpath(os.path.expanduser(local))
        if not os.path.isfile(lp):
            raise ConnectorError(f"no such file: {local}", "invalid")
        size = os.path.getsize(lp)
        if size > MAX_UPLOAD:
            raise ConnectorError("files over 4 MB need an upload session, which Pakman doesn't do yet", "invalid")
        rp = drive_path(remote or os.path.basename(lp))
        with open(lp, "rb") as f:
            data = f.read()
        r = self.http.request("PUT", f"{GRAPH}/me/drive/root:/{rp}:/content", headers=self._h({"Content-Type": "application/octet-stream"}),
                              params={"@microsoft.graph.conflictBehavior": "fail"}, data=data, ok=(200, 201)).json()
        if int(r.get("size", -1)) != size:
            raise ConnectorError("OneDrive stored a different size than the local file", "http")
        return f"Uploaded {os.path.basename(lp)} ({size} bytes) to OneDrive /{urllib.parse.unquote(rp)} (size verified)."
