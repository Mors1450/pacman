"""Phone calls/texts through the user's own Twilio account. The HTTP layer is a fake (labelled): nothing here dials anyone."""
import base64
import io
import json
import unittest
import urllib.parse

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext, DenyApprover
from pacman_ai.intel.phone import Phone, PhoneError, clean_number


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class PhoneTests(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.seen = []
        def opener(req):
            self.seen.append(req)
            return FakeResp(json.dumps({"sid": "CAxxxxxxxxxx", "status": "queued"}).encode())
        self.app.telephony._open = opener
        self.app.vault.init("master-password-1")

    def configure(self):
        self.app.telephony.setup("+1 (555) 123-4567", "+15550001111")
        self.app.vault.set("twilio_sid", "ACtest")
        self.app.vault.set("twilio_token", "tok123")

    def test_numbers_need_country_code(self):
        self.assertEqual(clean_number("+1 (555) 123-4567"), "+15551234567")
        for bad in ("5551234567", "+0123", "call me", ""):
            with self.assertRaises(PhoneError):
                clean_number(bad)

    def test_not_set_up_says_what_is_missing_and_sends_nothing(self):
        with self.assertRaises(PhoneError) as e:
            self.app.telephony.call_me("hello")
        self.assertIn("MISSING", str(e.exception))
        self.assertEqual(self.seen, [])

    def test_call_goes_to_the_configured_number_only_and_escapes_text(self):
        self.configure()
        out = self.app.telephony.call_me("Build <failed> & tests broke")
        self.assertIn("Calling you", out)
        req = self.seen[0]
        self.assertTrue(req.full_url.endswith("/Accounts/ACtest/Calls.json"))
        body = urllib.parse.parse_qs(req.data.decode())
        self.assertEqual(body["To"], ["+15551234567"])
        self.assertEqual(body["From"], ["+15550001111"])
        self.assertIn("&lt;failed&gt; &amp;", body["Twiml"][0])                  # the message can't inject markup
        self.assertEqual(req.get_header("Authorization"), "Basic " + base64.b64encode(b"ACtest:tok123").decode())

    def test_hourly_limit(self):
        self.configure()
        t = [1000.0]
        self.app.telephony._clock = lambda: t[0]
        for _ in range(3):
            self.app.telephony.text_me("hi")
        with self.assertRaises(PhoneError):
            self.app.telephony.text_me("one too many")
        t[0] += 3700
        self.assertIn("Text sent", self.app.telephony.text_me("later is fine"))

    def test_tool_asks_for_approval(self):
        self.configure()
        r = self.app.registry.call("telephony.call_me", {"message": "hi"}, CallContext(approver=DenyApprover()))
        self.assertFalse(r.ok)
        self.assertEqual(self.seen, [])
        r = self.app.registry.call("telephony.call_me", {"message": "hi"}, CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok, r.output)
        self.assertEqual(len(self.seen), 1)

    def test_phrases(self):
        from pacman_ai.core import offline
        self.assertEqual(offline.intent("call me and tell me the build failed")["tool"], "telephony.call_me")
        self.assertEqual(offline.intent("text me dinner is ready")["args"], {"message": "dinner is ready"})
        self.assertEqual(offline.intent("call me with my morning briefing")["tool"], "telephony.brief_call")


if __name__ == "__main__":
    unittest.main()
