import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.ext.homeassistant import HomeError
from pacman_ai.ext.phone import PhoneBridge

PAIRED = 4242


class FakeTelegram(BaseHTTPRequestHandler):
    sent: list = []
    updates: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        method = self.path.rsplit("/", 1)[-1]
        if method == "sendMessage":
            FakeTelegram.sent.append(body)
            out = {"ok": True, "result": {}}
        elif method == "getUpdates":
            ups, FakeTelegram.updates = FakeTelegram.updates, []
            out = {"ok": True, "result": ups}
        else:
            out = {"ok": False}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class FakeHA(BaseHTTPRequestHandler):
    calls: list = []
    auth: list = []
    STATES = [
        {"entity_id": "light.living_room", "state": "off", "attributes": {"friendly_name": "Living Room Lamp"}},
        {"entity_id": "light.kitchen", "state": "on", "attributes": {"friendly_name": "Kitchen Light"}},
        {"entity_id": "light.bedroom_left", "state": "off", "attributes": {"friendly_name": "Bedroom Left"}},
        {"entity_id": "light.bedroom_right", "state": "off", "attributes": {"friendly_name": "Bedroom Right"}},
        {"entity_id": "climate.hall", "state": "heat", "attributes": {"friendly_name": "Thermostat"}},
        {"entity_id": "lock.front_door", "state": "locked", "attributes": {"friendly_name": "Front Door"}},
        {"entity_id": "script.dangerous", "state": "off", "attributes": {"friendly_name": "Dangerous"}},
        {"entity_id": "sensor.temp", "state": "21", "attributes": {"friendly_name": "Temp", "unit_of_measurement": "C"}},
    ]

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        FakeHA.auth.append(self.headers.get("Authorization"))
        if self.headers.get("Authorization") != "Bearer ha-token":
            return self._send(401, {})
        if self.path == "/redirect":
            self.send_response(302); self.send_header("Location", "http://evil.example/"); self.end_headers(); return
        self._send(200, self.STATES)

    def do_POST(self):
        FakeHA.auth.append(self.headers.get("Authorization"))
        n = int(self.headers.get("Content-Length") or 0)
        FakeHA.calls.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
        self._send(200, [])


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Phone(PMCase):
    def setUp(self):
        super().setUp()
        FakeTelegram.sent, FakeTelegram.updates = [], []
        self.srv = serve(FakeTelegram)
        self.addCleanup(self.srv.shutdown)
        self.app = self.make_app()
        self.bridge = PhoneBridge(self.app, api_base=f"http://127.0.0.1:{self.srv.server_address[1]}")
        self.bridge.token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        self.addCleanup(self._drain)

    def _drain(self):
        end = time.time() + 5
        while self.bridge._busy and time.time() < end:
            time.sleep(0.02)

    def msg(self, text, chat=PAIRED, kind="private"):
        self.bridge.handle({"update_id": 1, "message": {"text": text, "chat": {"id": chat, "type": kind}}})

    def pair(self):
        code = self.bridge.new_pair_code()
        self.msg("/pair " + code)
        return code

    def last(self):
        return FakeTelegram.sent[-1]["text"] if FakeTelegram.sent else ""

    def wait_sent(self, n, secs=5):
        end = time.time() + secs
        while time.time() < end and len(FakeTelegram.sent) < n:
            time.sleep(0.02)

    def test_pairing_flow_single_use(self):
        code = self.pair()
        self.assertIn("Paired", self.last())
        self.assertEqual(self.bridge.chats(), [PAIRED])
        self.msg("/pair " + code, chat=9999)                          # reused code from another chat
        self.assertNotIn(9999, self.bridge.chats())

    def test_wrong_codes_lock_pairing(self):
        self.bridge.new_pair_code()
        for _ in range(5):
            self.msg("/pair WRONG1")
        self.assertIn("locked", (self.msg("/pair WRONG1"), self.last())[1].lower())
        with self.assertRaises(RuntimeError):
            self.bridge.new_pair_code()
        self.assertEqual(self.bridge.chats(), [])

    def test_code_stored_only_as_hash_and_visible_to_other_process(self):
        code = self.bridge.new_pair_code()
        raw = self.bridge._pair_path().read_text(encoding="utf-8")
        self.assertNotIn(code, raw)
        other = PhoneBridge(self.app, api_base=self.bridge.api_base)       # a separate bridge (like the running service)
        other.token = self.bridge.token
        other.handle({"update_id": 1, "message": {"text": "/pair " + code, "chat": {"id": 55, "type": "private"}}})
        self.assertEqual(self.bridge.chats(), [55])
        self.assertFalse(self.bridge._pair_path().exists())                 # deleted after use

    def test_expired_code(self):
        code = self.bridge.new_pair_code()
        d = self.bridge._load_pair()
        d["expires"] = time.time() - 1
        self.bridge._save_pair(d)
        self.msg("/pair " + code)
        self.assertIn("No pairing", self.last())
        self.assertEqual(self.bridge.chats(), [])

    def test_strangers_are_silently_ignored(self):
        self.pair()
        FakeTelegram.sent.clear()
        self.msg("hello", chat=777)
        self.msg("/status", chat=777)
        self.msg("stop", chat=777)
        self.assertEqual(FakeTelegram.sent, [])
        self.assertFalse(self.app.guardian.estopped)

    def test_group_chats_rejected(self):
        code = self.bridge.new_pair_code()
        self.msg("/pair " + code, chat=-100, kind="group")
        self.assertEqual(self.bridge.chats(), [])

    def test_stop_and_status(self):
        self.pair()
        self.msg("/status")
        self.assertIn("Pakman v", self.last())
        self.msg("/stop")
        self.assertTrue(self.app.guardian.estopped)
        self.assertIn("Emergency stop", self.last())

    def test_message_runs_with_phone_source_and_replies(self):
        self.pair()
        FakeTelegram.sent.clear()
        seen = {}
        orig = self.app.ask

        def ask(prompt, approver=None, source="user", images=None):
            seen.update(source=source, approver=type(approver).__name__)
            return orig(prompt, approver=approver, source=source)
        self.app.ask = ask
        self.script(self.app, [{"final": "Hello from your PC."}])
        self.msg("hi there")
        self.wait_sent(1)
        self.assertEqual(self.last(), "Hello from your PC.")
        self.assertEqual(seen, {"source": "phone", "approver": "PhoneApprover"})

    def test_private_talk_mode_never_reaches_phone(self):
        self.pair()
        FakeTelegram.sent.clear()
        called = []
        self.app.companion.handle = lambda t: called.append(t)
        self.script(self.app, [{"final": "ok"}])
        self.msg("I feel really sad today")
        self.wait_sent(1)
        self.assertEqual(called, [])

    def test_medium_risk_needs_code_and_high_is_blocked(self):
        self.pair()
        from pacman_ai.security.approvals import ApprovalRequest
        from pacman_ai.ext.phone import PhoneApprover
        self.app.cfg.set("phone.approval_timeout", 3)
        ap = PhoneApprover(self.bridge, PAIRED)
        FakeTelegram.sent.clear()
        # HIGH blocked outright
        self.assertFalse(ap.request(ApprovalRequest("fs.delete", "rm x", 3, "r")))
        self.assertIn("high-risk", self.last())
        # medium: wrong code, then right code
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("v", ap.request(ApprovalRequest("fs.write", "write x", 2, "r", args={"path": "x"}))))
        t.start()
        self.wait_sent(2)
        code = [m["text"] for m in FakeTelegram.sent if "Reply YES" in m["text"]][0].split("YES ")[1].split(" ")[0]
        self.msg("yes")                                               # bare yes does nothing
        self.assertTrue(t.is_alive())
        self.msg("YES 0000" if code != "0000" else "YES 1111")
        t.join(5)
        self.assertFalse(res["v"])                                    # wrong code -> not approved
        # right code approves
        res.clear()
        FakeTelegram.sent.clear()
        t = threading.Thread(target=lambda: res.setdefault("v", ap.request(ApprovalRequest("fs.write", "write x", 2, "r", args={"path": "x"}))))
        t.start()
        self.wait_sent(1)
        code = FakeTelegram.sent[0]["text"].split("YES ")[1].split(" ")[0]
        self.msg(f"YES {code}")
        t.join(5)
        self.assertTrue(res["v"])

    def test_approval_timeout_denies(self):
        self.pair()
        from pacman_ai.security.approvals import ApprovalRequest
        from pacman_ai.ext.phone import PhoneApprover
        self.app.cfg.set("phone.approval_timeout", 0.2)
        self.assertFalse(PhoneApprover(self.bridge, PAIRED).request(ApprovalRequest("terminal.run", "ls", 2, "r")))

    def test_rate_limit(self):
        self.pair()
        self.app.cfg.set("phone.rate_per_minute", 3)
        FakeTelegram.sent.clear()
        for _ in range(6):
            self.msg("/status")
        self.assertTrue(any("Slow down" in m["text"] for m in FakeTelegram.sent))

    def test_poll_once_over_http_advances_offset(self):
        FakeTelegram.updates = [{"update_id": 10, "message": {"text": "/status", "chat": {"id": 5, "type": "private"}}}]
        self.assertEqual(self.bridge.poll_once(timeout=0), 1)
        self.assertEqual(self.bridge._offset, 11)

    def test_errors_never_leak_token(self):
        self.bridge.api_base = "http://127.0.0.1:1"
        try:
            self.bridge._call("getUpdates", {}, timeout=1)
        except RuntimeError as e:
            self.assertNotIn("ABCDEFGHIJ", str(e))
            self.assertNotIn("123456", str(e))

    def test_outgoing_messages_redacted_and_capped(self):
        from pacman_ai.util import register_secret
        register_secret("TOPSECRETVALUE99")
        self.bridge.send(1, "key is TOPSECRETVALUE99 " + "x" * 9000)
        t = FakeTelegram.sent[-1]["text"]
        self.assertNotIn("TOPSECRETVALUE99", t)
        self.assertLessEqual(len(t), 3500)

    def test_token_format_validation(self):
        import os
        os.environ["PACMAN_TELEGRAM_TOKEN"] = "nonsense"
        self.addCleanup(os.environ.pop, "PACMAN_TELEGRAM_TOKEN", None)
        self.assertFalse(self.bridge.configured())
        os.environ["PACMAN_TELEGRAM_TOKEN"] = "123456789:AAH_abcdefghijklmnopqrstuvwxyz0123"
        self.assertTrue(self.bridge.configured())


class Home(PMCase):
    def setUp(self):
        super().setUp()
        FakeHA.calls, FakeHA.auth = [], []
        self.srv = serve(FakeHA)
        self.addCleanup(self.srv.shutdown)
        import os
        os.environ["PACMAN_HA_TOKEN"] = "ha-token"
        self.addCleanup(os.environ.pop, "PACMAN_HA_TOKEN", None)
        self.app = self.make_app()
        self.app.cfg.set("home.url", f"http://127.0.0.1:{self.srv.server_address[1]}")

    def test_not_configured_message(self):
        self.app.cfg.set("home.url", "")
        r = self.app.registry.call("home.list", {})
        self.assertFalse(r.ok)
        self.assertIn("isn't set up", r.output)

    def test_list_hides_sensors_and_scripts(self):
        out = self.app.home.list_text()
        self.assertIn("light.kitchen", out)
        self.assertNotIn("sensor.temp", out)
        self.assertNotIn("script.dangerous", out)
        self.assertIn("21C", self.app.home.list_text("sensor"))

    def test_control_by_name(self):
        self.assertIn("turn on", self.app.home.call("living room lamp", "turn_on", {"brightness_pct": 40, "evil": "x"}))
        path, body = FakeHA.calls[-1]
        self.assertEqual(path, "/api/services/light/turn_on")
        self.assertEqual(body, {"entity_id": "light.living_room", "brightness_pct": 40})     # unknown keys dropped

    def test_ambiguous_name_asks(self):
        with self.assertRaisesRegex(HomeError, "several devices"):
            self.app.home.call("bedroom", "turn_off")
        self.assertEqual(FakeHA.calls, [])

    def test_unknown_device_and_bad_service(self):
        with self.assertRaisesRegex(HomeError, "couldn't find"):
            self.app.home.call("spaceship", "turn_on")
        with self.assertRaisesRegex(HomeError, "isn't an allowed action"):
            self.app.home.call("light.kitchen", "delete_everything")

    def test_scripts_never_controllable(self):
        with self.assertRaises(HomeError):
            self.app.home.call("script.dangerous", "turn_on")
        self.assertEqual(FakeHA.calls, [])

    def test_locks_blocked_by_default_high_risk_when_enabled(self):
        with self.assertRaisesRegex(HomeError, "blocked"):
            self.app.home.call("lock.front_door", "unlock")
        self.assertEqual(self.app.home.risk_of("lock.front_door")[0], 3)
        self.assertEqual(self.app.home.risk_of("front door")[0], 3)
        self.assertEqual(self.app.home.risk_of("light.kitchen")[0], 1)
        self.assertEqual(self.app.home.risk_of("climate.hall")[0], 2)
        self.app.cfg.set("home.allow_sensitive", True)
        self.assertIn("unlock", self.app.home.call("lock.front_door", "unlock"))

    def test_tool_risk_forces_approval_for_locks(self):
        self.app.cfg.set("home.allow_sensitive", True)
        from base import AlwaysYes
        ap = AlwaysYes()
        r = self.app.registry.call("home.control", {"device": "lock.front_door", "action": "unlock"},
                                   __import__("pacman_ai.ext.registry", fromlist=["x"]).CallContext(approver=ap))
        self.assertTrue(r.ok, r.output)
        self.assertEqual(len(ap.requests), 1)                       # HIGH risk always asks
        self.assertEqual(ap.requests[0].level, 3)

    def test_token_only_sent_and_bad_token_message(self):
        self.app.home.list_text()
        self.assertTrue(all(a == "Bearer ha-token" for a in FakeHA.auth))
        import os
        os.environ["PACMAN_HA_TOKEN"] = "wrong"
        with self.assertRaisesRegex(HomeError, "rejected the token"):
            self.app.home.list_text()

    def test_redirects_not_followed(self):
        with self.assertRaisesRegex(HomeError, "redirected"):
            self.app.home._req("GET", "/redirect")

    def test_bad_url_scheme(self):
        self.app.cfg.set("home.url", "file:///etc/passwd")
        self.assertFalse(self.app.home.configured())
        with self.assertRaises(HomeError):
            self.app.home.base()

    def test_unreachable(self):
        self.app.cfg.set("home.url", "http://127.0.0.1:1")
        with self.assertRaisesRegex(HomeError, "couldn't reach"):
            self.app.home.list_text()

    def test_intents_dont_swallow_computer_commands(self):
        i = offline.intent
        self.assertEqual(i("turn off the living room light")["tool"], "home.control")
        self.assertEqual(i("turn on the kitchen lights")["args"]["device"], "kitchen")
        self.assertEqual(i("set the thermostat to 21")["args"]["action"], "set_temperature")
        self.assertEqual(i("list my smart devices")["tool"], "home.list")
        for cmd in ("turn off the screen", "turn off wifi", "turn on bluetooth", "turn off the monitor", "turn on night light"):
            r = i(cmd)
            self.assertTrue(r is None or r["tool"] != "home.control", cmd)


if __name__ == "__main__":
    unittest.main()
