"""Phone: Pakman can CALL you (it speaks a message) or TEXT you, through your own Twilio account.

Honest limits:
 * outbound only. Taking calls needs a public web address that a phone company can reach; a PC behind a home router doesn't have one;
 * it needs YOUR Twilio account (account SID + auth token stored in the Vault, a Twilio phone number, and your own number). Calls and texts cost money;
 * every call/text asks for approval (risk 3) and is rate-limited (default 3 per hour) so a bug can never run up a bill;
 * only the number you configured can be called: Pakman will not dial anything else.
"""
from __future__ import annotations

import base64
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape

E164 = re.compile(r"^\+[1-9]\d{7,14}$")
API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/{what}.json"


class PhoneError(Exception):
    pass


def clean_number(n: str) -> str:
    n = re.sub(r"[ ()\-.]", "", str(n or ""))
    if not E164.match(n):
        raise PhoneError("numbers must include the country code, like +15551234567")
    return n


class Phone:
    def __init__(self, cfg, vault, audit=None, opener=None, clock=time.time):
        self.cfg, self.vault, self.audit = cfg, vault, audit
        self._open = opener or (lambda req: urllib.request.urlopen(req, timeout=20))
        self._clock = clock
        self._sent: list[float] = []

    def setup(self, my_number: str, twilio_number: str) -> str:
        self.cfg.set("phone.my_number", clean_number(my_number))
        self.cfg.set("phone.twilio_from", clean_number(twilio_number))
        return ("Saved. Now put your Twilio Account SID in the Vault as 'twilio_sid' and the Auth Token as 'twilio_token' "
                "(Settings > Vault). Pakman will only ever call or text " + self.cfg.get("phone.my_number") + ".")

    def status(self) -> str:
        have = {"your number": bool(self.cfg.get("phone.my_number")), "Twilio number": bool(self.cfg.get("phone.twilio_from")),
                "Twilio SID in the Vault": bool(self.vault.get("twilio_sid")), "Twilio token in the Vault": bool(self.vault.get("twilio_token"))}
        lines = [f"{'OK     ' if v else 'MISSING'} {k}" for k, v in have.items()]
        lines.append("Calls and texts are outbound only. Each one asks your approval and is limited to "
                     f"{int(self.cfg.get('phone.max_per_hour', 3))} per hour.")
        return "\n".join(lines)

    def _ready(self) -> tuple[str, str, str, str]:
        me, frm = self.cfg.get("phone.my_number"), self.cfg.get("phone.twilio_from")
        sid, tok = self.vault.get("twilio_sid"), self.vault.get("twilio_token")
        if not (me and frm and sid and tok):
            raise PhoneError("phone isn't set up yet:\n" + self.status())
        return clean_number(me), clean_number(frm), sid, tok

    def _limit(self) -> None:
        now = self._clock()
        self._sent = [t for t in self._sent if now - t < 3600]
        if len(self._sent) >= int(self.cfg.get("phone.max_per_hour", 3)):
            raise PhoneError("that's the hourly limit for calls and texts (a safety limit so a bug can't run up your bill)")
        self._sent.append(now)

    def _post(self, what: str, fields: dict) -> dict:
        me, frm, sid, tok = self._ready()
        self._limit()
        data = urllib.parse.urlencode({**fields, "To": me, "From": frm}).encode()
        req = urllib.request.Request(API.format(sid=urllib.parse.quote(sid), what=what), data=data, method="POST")
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{sid}:{tok}".encode()).decode())
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with self._open(req) as r:
                import json
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise PhoneError(f"Twilio refused it (HTTP {e.code}). Check the SID, token and numbers.") from None
        except (urllib.error.URLError, OSError) as e:
            raise PhoneError(f"couldn't reach Twilio: {e}") from None

    def call_me(self, message: str) -> str:
        message = str(message).strip()[:600]
        if not message:
            raise PhoneError("nothing to say")
        r = self._post("Calls", {"Twiml": f"<Response><Say>{escape(message)}</Say></Response>"})
        if self.audit:
            self.audit.log("phone_call", chars=len(message), sid=str(r.get("sid", ""))[:8])
        return f"Calling you now (status: {r.get('status', 'queued')})."

    def text_me(self, message: str) -> str:
        message = str(message).strip()[:600]
        if not message:
            raise PhoneError("nothing to send")
        r = self._post("Messages", {"Body": message})
        if self.audit:
            self.audit.log("phone_text", chars=len(message), sid=str(r.get("sid", ""))[:8])
        return f"Text sent (status: {r.get('status', 'queued')})."
