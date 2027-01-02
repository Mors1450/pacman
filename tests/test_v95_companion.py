"""Secure phone companion: pairing, device secrets, HMAC request signing, replay/skew rejection, lockout, revocation,
approvals bound to one exact action, Emergency Stop, the remote policy (no shell/admin/secrets remotely) and the Telegram
bridge sharing the same devices and approvals.

The HTTPS tests use a REAL TLS socket on 127.0.0.1 with the certificate Pakman generates; the phone side is simulated in
Python (same canonical string the phone page signs with WebCrypto). The model is scripted (a labelled mock)."""
import hashlib
import http.client
import json
import secrets
import ssl
import threading
import time
import unittest

from base import AlwaysYes, PMCase
from pacman_ai.ext.companion import auth as A
from pacman_ai.ext.companion.approvals import ApprovalHub, RemoteApprover
from pacman_ai.ext.companion.policy import args_digest, can_approve_remotely, remote_denied
from pacman_ai.ext.registry import CallContext, Tool
from pacman_ai.security.approvals import ApprovalRequest


class Clock:
    def __init__(self, t=1_700_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def wait_for(pred, secs=12.0, every=0.25):
    # a quarter-second poll, like a phone app: polling every 30 ms tripped the server's real 120-requests-a-minute limit
    # (HTTP 429) once a request took a few seconds on CI-Windows (run 51530064582)
    end = time.time() + secs
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(every)
    return pred()


def audit_kinds(app, kind):
    return [e for e in app.audit.tail(400) if e["kind"] == kind]


# ------------------------------------------------------------------ pure auth pieces
class PairingAndDevices(PMCase):
    def test_code_single_use_and_expiry(self):
        clk = Clock()
        p = A.PairingCode(clock=clk)
        code = p.new()
        self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertEqual(p.redeem(code.lower().replace("-", " ")), (True, "ok"))      # forgiving format
        self.assertFalse(p.redeem(code)[0])                                             # single use
        code = p.new()
        clk.t += A.PAIR_TTL + 1
        self.assertIn("no pairing code", p.redeem(code)[1])

    def test_wrong_codes_lock_pairing(self):
        clk = Clock()
        p = A.PairingCode(clock=clk)
        code = p.new()
        for _ in range(A.PAIR_MAX_FAILS):
            self.assertFalse(p.redeem("ZZZZ-ZZZZ")[0])
        self.assertTrue(p.locked())
        self.assertFalse(p.redeem(code)[0])                                             # the real code is burnt too
        with self.assertRaises(RuntimeError):
            p.new()
        clk.t += A.PAIR_LOCK + 1
        self.assertFalse(p.locked())

    def test_secret_stored_only_as_salted_hash_and_revocation_is_final(self):
        from pacman_ai import paths
        store = A.DeviceStore(paths.file("devs.json"))
        dev, secret = store.add_lan("Caleb's <b>phone</b>")
        raw = paths.file("devs.json").read_text(encoding="utf-8")
        self.assertNotIn(secret, raw)
        self.assertNotIn("<b>", raw)
        self.assertTrue(store.check_secret(dev, secret))
        self.assertFalse(store.check_secret(dev, secret[:-2] + "AA"))
        self.assertFalse(store.check_secret("lan-nope", secret))
        self.assertTrue(store.revoke(dev))
        self.assertFalse(store.check_secret(dev, secret))
        d = json.loads(paths.file("devs.json").read_text(encoding="utf-8"))[dev]
        self.assertNotIn("verifier", d)                                                  # can't be un-revoked by editing the file
        self.assertEqual(store.list(), [])
        self.assertEqual(len(store.list(include_revoked=True)), 1)


class Signatures(unittest.TestCase):
    def setUp(self):
        self.clk = Clock()
        self.s = A.Sessions(clock=self.clk)
        self.sid, key = self.s.open("lan-abc")
        self.key = A._unb64(key)

    def headers(self, method, path, body=b"", ts=None, nonce=None, key=None):
        ts = str(int(self.clk.t if ts is None else ts))
        nonce = nonce or secrets.token_urlsafe(18)
        return {"X-PM-Session": self.sid, "X-PM-Ts": ts, "X-PM-Nonce": nonce,
                "X-PM-Sig": A.sign(key or self.key, method, path, ts, nonce, body)}

    def test_valid_request(self):
        self.assertEqual(self.s.verify("POST", "/api/ask", self.headers("POST", "/api/ask", b'{"text":"hi"}'), b'{"text":"hi"}'), "lan-abc")

    def test_replay_rejected(self):
        h = self.headers("GET", "/api/status")
        self.s.verify("GET", "/api/status", h, b"")
        with self.assertRaisesRegex(A.AuthError, "replay"):
            self.s.verify("GET", "/api/status", h, b"")

    def test_tampering_rejected(self):
        h = self.headers("POST", "/api/ask", b'{"text":"hi"}')
        for method, path, body in (("POST", "/api/ask", b'{"text":"rm"}'), ("POST", "/api/estop", b'{"text":"hi"}'),
                                   ("GET", "/api/ask", b'{"text":"hi"}')):
            with self.assertRaisesRegex(A.AuthError, "bad signature"):
                self.s.verify(method, path, dict(h), body)
        with self.assertRaisesRegex(A.AuthError, "bad signature"):
            self.s.verify("POST", "/api/ask", self.headers("POST", "/api/ask", b"", key=b"x" * 32), b"")

    def test_clock_skew_window(self):
        with self.assertRaisesRegex(A.AuthError, "clock-skew"):
            self.s.verify("GET", "/api/status", self.headers("GET", "/api/status", ts=self.clk.t - A.SKEW - 5), b"")
        with self.assertRaisesRegex(A.AuthError, "clock-skew"):
            self.s.verify("GET", "/api/status", self.headers("GET", "/api/status", ts=self.clk.t + A.SKEW + 5), b"")
        self.s.verify("GET", "/api/status", self.headers("GET", "/api/status", ts=self.clk.t - A.SKEW + 5), b"")

    def test_session_expiry_and_drop(self):
        self.clk.t += A.SESSION_TTL + 1
        with self.assertRaisesRegex(A.AuthError, "expired"):
            self.s.verify("GET", "/x", self.headers("GET", "/x"), b"")
        self.sid, key = self.s.open("lan-abc")
        self.key = A._unb64(key)
        self.assertEqual(self.s.drop_device("lan-abc"), 1)
        with self.assertRaisesRegex(A.AuthError, "unknown"):
            self.s.verify("GET", "/x", self.headers("GET", "/x"), b"")

    def test_missing_or_malformed_headers(self):
        with self.assertRaises(A.AuthError):
            self.s.verify("GET", "/x", {}, b"")
        h = self.headers("GET", "/x")
        h["X-PM-Nonce"] = "short"
        with self.assertRaisesRegex(A.AuthError, "malformed"):
            self.s.verify("GET", "/x", h, b"")

    def test_lockout(self):
        clk = Clock()
        lk = A.Lockout(per_key=3, overall=100, clock=clk)
        for _ in range(3):
            lk.fail("10.0.0.9")
        self.assertTrue(lk.locked("10.0.0.9"))
        self.assertFalse(lk.locked("10.0.0.10"))
        clk.t += 901
        self.assertFalse(lk.locked("10.0.0.9"))


# ------------------------------------------------------------------ the remote policy on the REAL registry
class RemotePolicy(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.ran = []
        self.app.registry.register(Tool("test.change", "a medium-risk test action", {"x?": "value"}, lambda x="": self.ran.append(x) or "changed", 2))
        self.app.registry.register(Tool("test.low", "a low-risk test action", {}, lambda: self.ran.append("low") or "ok", 1))

    def test_policy_tables(self):
        for t in ("terminal.run", "sandbox.run", "admin.check", "admin.service", "vault.names", "schedule.add", "trigger.add",
                  "bg.start", "git.run", "self.apply", "plugin.install", "integration.call"):
            self.assertTrue(remote_denied(t), t)
        for t in ("mission.status", "system.time", "weather.get", "fs.read"):
            self.assertFalse(remote_denied(t), t)
        self.assertFalse(can_approve_remotely("fs.delete", 3, self.app.cfg)[0])
        self.app.cfg.set("phone.allow_high", True)
        self.assertTrue(can_approve_remotely("fs.delete", 3, self.app.cfg)[0])
        self.assertFalse(can_approve_remotely("admin.check", 3, self.app.cfg)[0])         # UAC never approvable remotely

    def test_remote_cannot_run_terminal_even_when_approver_says_yes(self):
        yes = AlwaysYes()
        r = self.app.registry.call("terminal.run", {"command": "Write-Output pwned"}, CallContext(approver=yes, source="phone"))
        self.assertFalse(r.ok)
        self.assertTrue(r.denied)
        self.assertEqual(yes.requests, [])                                               # not even offered for approval
        self.assertIn("never run from a remote device", r.output)
        self.assertTrue(audit_kinds(self.app, "tool_denied"))
        self.assertFalse(audit_kinds(self.app, "tool_call"))
        r = self.app.registry.call("sandbox.run", {"language": "python", "code": "print(1)"}, CallContext(approver=yes, source="phone"))
        self.assertTrue(r.denied)

    def test_admin_denied_remotely_even_with_allow_high(self):
        self.app.cfg.set("phone.allow_high", True)
        yes = AlwaysYes()
        r = self.app.registry.call("admin.check", {}, CallContext(approver=yes, source="phone"))
        self.assertTrue(r.denied)
        self.assertEqual(yes.requests, [])

    def test_local_user_unaffected(self):
        yes = AlwaysYes()
        r = self.app.registry.call("test.change", {"x": "1"}, CallContext(approver=yes, source="user"))
        self.assertTrue(r.ok)

    def test_remembered_grant_and_allow_policy_ignored_remotely(self):
        self.app.permissions.grant("test.change")
        self.app.permissions.set("test.change", "allow")
        yes = AlwaysYes()
        self.assertTrue(self.app.registry.call("test.change", {}, CallContext(approver=yes, source="user")).ok)
        self.assertEqual(yes.requests, [])                                               # at the PC: the grant applies
        r = self.app.registry.call("test.change", {"x": "2"}, CallContext(approver=yes, source="phone"))
        self.assertTrue(r.ok)
        self.assertEqual([q.tool for q in yes.requests], ["test.change"])                # from the phone: fresh approval

    def test_low_risk_runs_without_a_phone_prompt(self):
        yes = AlwaysYes()
        self.assertTrue(self.app.registry.call("test.low", {}, CallContext(approver=yes, source="phone")).ok)
        self.assertEqual(yes.requests, [])

    def test_remote_tool_calls_are_audited_with_device_id(self):
        hub = ApprovalHub(self.app.cfg, self.app.audit)
        ap = RemoteApprover(hub, "lan-dev1", 5)
        threading.Timer(0.3, lambda: [hub.resolve("lan-dev1", p["id"], True, p["digest"]) for p in hub.pending("lan-dev1")]).start()
        r = self.app.registry.call("test.change", {"x": "3"}, CallContext(approver=ap, source="phone"))
        self.assertTrue(r.ok, r.output)
        call = audit_kinds(self.app, "tool_call")[-1]
        self.assertEqual(call["data"]["device"], "lan-dev1")
        self.assertEqual(audit_kinds(self.app, "remote_approval")[-1]["data"]["device"], "lan-dev1")
        ok, _ = self.app.audit.verify()[:2]
        self.assertTrue(ok)


class ApprovalBinding(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.clk = Clock()
        self.hub = ApprovalHub(self.app.cfg, self.app.audit, clock=self.clk)

    def req(self, args=None):
        return ApprovalRequest("fs.write", "write a file", 2, "r", args=args or {"path": "a.txt", "content": "x"})

    def test_digest_device_and_expiry_bound(self):
        rec = self.hub.open("lan-a", self.req(), ttl=60)
        other = args_digest("fs.write", {"path": "b.txt", "content": "x"})
        self.assertEqual(self.hub.resolve("lan-a", rec["id"], True, other)[1], "that approval was for a different action")
        self.assertFalse(self.hub.resolve("lan-b", rec["id"], True, rec["digest"])[0])   # another phone
        self.assertFalse(self.hub.resolve("lan-a", "made-up-id", True, rec["digest"])[0])
        self.clk.t += 61
        self.assertEqual(self.hub.resolve("lan-a", rec["id"], True, rec["digest"])[1], "that approval expired")
        self.assertIsNone(rec["result"])

    def test_correct_answer_once(self):
        rec = self.hub.open("lan-a", self.req(), ttl=60)
        self.assertTrue(self.hub.resolve("lan-a", rec["id"], True, rec["digest"])[0])
        self.assertFalse(self.hub.resolve("lan-a", rec["id"], False, rec["digest"])[0])  # already answered
        self.assertTrue(self.hub.wait(rec))

    def test_unanswered_expires_into_deny(self):
        hub = ApprovalHub(self.app.cfg, self.app.audit)
        self.assertFalse(RemoteApprover(hub, "lan-a", 0.2).request(self.req()))
        self.assertTrue(audit_kinds(self.app, "remote_approval_expired"))

    def test_revoked_device_cannot_be_asked(self):
        self.hub.active = lambda d: False
        self.assertIsNone(self.hub.open("lan-a", self.req(), ttl=60))


# ------------------------------------------------------------------ the real HTTPS server on 127.0.0.1
class Phone:
    """A test stand-in for the phone page: pins the certificate fingerprint and signs like phone.js."""

    def __init__(self, host, port, fp):
        self.host, self.port, self.fp = host, port, fp
        self.sid = self.key = None
        self.offset = 0

    def _conn(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE                                                  # self-signed: we pin the fingerprint instead
        c = http.client.HTTPSConnection(self.host, self.port, context=ctx, timeout=10)
        c.connect()
        der = c.sock.getpeercert(binary_form=True)
        got = hashlib.sha256(der).hexdigest().upper()
        if ":".join(got[i:i + 2] for i in range(0, 64, 2)) != self.fp:
            raise AssertionError("certificate fingerprint mismatch")
        return c

    def raw(self, method, path, body=b"", headers=None):
        c = self._conn()
        h = {"Host": f"{self.host}:{self.port}", **(headers or {})}
        if body:
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=body or None, headers=h)
        r = c.getresponse()
        data = r.read()
        hdrs = dict(r.getheaders())
        c.close()
        try:
            return r.status, json.loads(data or b"{}"), hdrs
        except ValueError:
            return r.status, data, hdrs

    def post(self, path, obj):
        return self.raw("POST", path, json.dumps(obj).encode())[:2]

    def sign_headers(self, method, path, body=b""):
        ts, nonce = str(int(time.time()) + self.offset), secrets.token_urlsafe(18)
        return {"X-PM-Session": self.sid, "X-PM-Ts": ts, "X-PM-Nonce": nonce, "X-PM-Sig": A.sign(self.key, method, path, ts, nonce, body)}

    def signed(self, method, path, obj=None):
        body = json.dumps(obj).encode() if obj is not None else b""
        h = self.sign_headers(method, path, body)
        st, d, _ = self.raw(method, path, body, h)
        return st, d

    def login(self, device, secret):
        st, d = self.post("/api/session", {"device": device, "secret": secret})
        if st == 200:
            self.sid, self.key = d["session"], A._unb64(d["key"])
            self.offset = d["server_time"] - int(time.time())
        return st


class LanDefaults(PMCase):
    def test_off_by_default(self):
        fresh = self.make_app()
        self.assertFalse(fresh.cfg.get("remote.enabled"))
        self.assertFalse(fresh.remote.running())
        from pacman_ai.ext.companion.server import CompanionError
        with self.assertRaises(CompanionError):
            fresh.remote.start()

    def test_refuses_public_bind(self):
        from pacman_ai.ext.companion.server import CompanionError
        fresh = self.make_app()
        fresh.cfg.set("remote.enabled", True)
        for bad in ("0.0.0.0", "8.8.8.8", "not-an-ip"):
            fresh.cfg.set("remote.bind", bad)
            with self.assertRaises(CompanionError):
                fresh.remote.start()


class LanServer(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.cfg.set("remote.enabled", True)
        self.app.cfg.set("remote.bind", "127.0.0.1")
        self.app.cfg.set("remote.port", 0)
        self.rc = self.app.remote
        st = self.rc.start()
        self.addCleanup(self.rc.stop)
        self.assertTrue(st["running"])
        self.phone = Phone("127.0.0.1", self.rc.port, self.rc.fp)

    def pair(self, name="Test phone"):
        code = self.rc.new_pair_code()["code"]
        st, d = self.phone.post("/api/pair", {"code": code, "name": name})
        self.assertEqual(st, 200, d)
        self.assertEqual(self.phone.login(d["device"], d["secret"]), 200)
        return d["device"], d["secret"]

    def test_page_has_strict_csp_and_no_secrets(self):
        st, body, h = self.phone.raw("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("default-src 'none'", h["Content-Security-Policy"])
        self.assertIn("script-src 'self'", h["Content-Security-Policy"])
        self.assertNotIn("unsafe", h["Content-Security-Policy"])
        self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertNotIn(b"<script>", body)                                              # no inline script
        st, _, h = self.phone.raw("GET", "/phone.js")
        self.assertEqual(st, 200)

    def test_wrong_host_rejected(self):
        st, _, _ = self.phone.raw("GET", "/", headers={"Host": "evil.example"})
        self.assertEqual(st, 421)

    def test_pair_login_status_and_replay(self):
        dev, _ = self.pair()
        st, d = self.phone.signed("GET", "/api/status")
        self.assertEqual(st, 200, d)
        self.assertFalse(d["estop"])
        self.assertEqual(d["device"], "Test phone")
        h = self.phone.sign_headers("GET", "/api/status")
        self.assertEqual(self.phone.raw("GET", "/api/status", b"", h)[0], 200)
        self.assertEqual(self.phone.raw("GET", "/api/status", b"", h)[0], 401)           # replay
        self.assertEqual(self.phone.raw("GET", "/api/status")[0], 401)                   # unsigned
        self.assertTrue(audit_kinds(self.app, "companion_paired"))
        self.assertTrue(any("replay" in e["data"]["reason"] for e in audit_kinds(self.app, "companion_auth_fail")))
        self.assertEqual([x["id"] for x in self.rc.devices()], [dev])

    def test_code_is_single_use_over_the_wire(self):
        code = self.rc.new_pair_code()["code"]
        self.assertEqual(self.phone.post("/api/pair", {"code": code, "name": "a"})[0], 200)
        self.assertEqual(self.phone.post("/api/pair", {"code": code, "name": "b"})[0], 401)

    def test_brute_force_locks_the_address(self):
        self.rc.new_pair_code()
        codes = [self.phone.post("/api/pair", {"code": "ZZZZ-ZZZZ"})[0] for _ in range(10)]
        self.assertIn(401, codes)
        self.assertEqual(codes[-1], 429)
        self.assertEqual(self.phone.raw("GET", "/")[0], 429)

    def test_revocation_from_pc_is_immediate(self):
        dev, secret = self.pair()
        self.assertEqual(self.phone.signed("GET", "/api/status")[0], 200)
        self.assertTrue(self.rc.revoke(dev))
        self.assertEqual(self.phone.signed("GET", "/api/status")[0], 401)
        self.assertEqual(self.phone.login(dev, secret), 401)
        self.assertTrue(audit_kinds(self.app, "companion_revoked"))

    def test_unpair_and_panic_from_phone(self):
        dev1, s1 = self.pair("one")
        p1 = self.phone
        self.phone = Phone("127.0.0.1", self.rc.port, self.rc.fp)
        dev2, s2 = self.pair("two")
        st, d = self.phone.signed("POST", "/api/panic", {})
        self.assertEqual(st, 200, d)
        self.assertTrue(self.app.guardian.estopped)
        self.assertEqual(self.rc.devices(), [])
        self.assertEqual(p1.signed("GET", "/api/status")[0], 401)
        self.assertEqual(p1.login(dev1, s1), 401)

    def test_estop_from_phone_and_no_remote_resume(self):
        self.pair()
        st, d = self.phone.signed("POST", "/api/estop", {})
        self.assertEqual((st, d.get("estop")), (200, True))
        self.assertTrue(self.app.guardian.estopped)
        self.assertEqual(self.phone.signed("POST", "/api/resume", {})[0], 404)          # there is no such route
        st, d = self.phone.signed("POST", "/api/ask", {"text": "hello"})
        self.assertEqual(st, 409)
        self.assertIn("Emergency Stop", d["error"])
        self.assertTrue(any("phone lan-" in e["data"]["reason"] for e in audit_kinds(self.app, "emergency_stop")))

    def test_ask_runs_through_orchestrator_and_terminal_is_refused(self):
        self.pair()
        self.script(self.app, [{"tool": "terminal.run", "args": {"command": "Write-Output pwned"}}, {"final": "I can't run commands from the phone."}])
        st, d = self.phone.signed("POST", "/api/ask", {"text": "run the command whoami"})
        self.assertEqual(st, 200, d)
        rid = d["id"]
        r = wait_for(lambda: (lambda x: x[1] if x[1].get("status") != "running" else None)(self.phone.signed("GET", f"/api/request?id={rid}")))
        self.assertEqual(r["status"], "done")
        denied = [e for e in audit_kinds(self.app, "tool_denied") if e["data"]["tool"] == "terminal.run"]
        self.assertTrue(denied)
        self.assertEqual(denied[-1]["data"]["source"], "phone")
        self.assertTrue(denied[-1]["data"]["device"].startswith("lan-"))
        self.assertFalse([e for e in audit_kinds(self.app, "tool_call") if e["data"]["tool"] == "terminal.run"])

    def test_remote_approval_flow_bound_to_exact_action(self):
        dev, _ = self.pair()
        ran = []
        self.app.registry.register(Tool("test.change", "a medium-risk test action", {"x?": "v"}, lambda x="": ran.append(x) or "changed", 2))
        self.script(self.app, [{"tool": "test.change", "args": {"x": "42"}}, {"final": "Changed it."}])
        st, d = self.phone.signed("POST", "/api/ask", {"text": "change it please"})
        self.assertEqual(st, 200, d)
        ap = wait_for(lambda: self.phone.signed("GET", "/api/status")[1]["approvals"])
        self.assertEqual(ap[0]["tool"], "test.change")
        self.assertEqual(ran, [])                                                         # nothing ran before approval
        st, d = self.phone.signed("POST", "/api/approve", {"id": ap[0]["id"], "approve": True, "digest": "0" * 32})
        self.assertEqual((st, d["message"]), (409, "that approval was for a different action"))
        st, d = self.phone.signed("POST", "/api/approve", {"id": ap[0]["id"], "approve": True, "digest": ap[0]["digest"]})
        self.assertEqual(st, 200, d)
        self.assertTrue(wait_for(lambda: ran))
        self.assertEqual(ran, ["42"])
        call = [e for e in audit_kinds(self.app, "tool_call") if e["data"]["tool"] == "test.change"][-1]
        self.assertEqual(call["data"]["device"], dev)

    def test_phone_can_answer_pc_approvals_but_never_admin(self):
        self.pair()
        res = {}
        threading.Thread(target=lambda: res.setdefault("a", self.app.broker.request(ApprovalRequest("fs.write", "w", 2, "r", args={"path": "p"}))), daemon=True).start()
        threading.Thread(target=lambda: res.setdefault("b", self.app.broker.request(ApprovalRequest("admin.check", "uac", 3, "r"))), daemon=True).start()
        ap = wait_for(lambda: self.phone.signed("GET", "/api/status")[1]["approvals"])
        self.assertEqual([a["tool"] for a in ap], ["fs.write"])                           # the UAC one is never shown
        admin = next(r for r in wait_for(lambda: len(self.app.broker.pending()) == 2 and self.app.broker.pending()) if r.tool == "admin.check")
        st, d = self.phone.signed("POST", "/api/approve", {"id": f"pc-{admin.id}", "approve": True, "digest": args_digest("admin.check", {})})
        self.assertEqual(st, 409)
        st, d = self.phone.signed("POST", "/api/approve", {"id": ap[0]["id"], "approve": True, "digest": ap[0]["digest"]})
        self.assertEqual(st, 200, d)
        self.assertTrue(wait_for(lambda: "a" in res))
        self.assertTrue(res["a"])
        self.app.broker.cancel_all()
        self.assertTrue(wait_for(lambda: "b" in res))
        self.assertFalse(res["b"])

    def test_estop_denies_waiting_remote_approvals(self):
        dev, _ = self.pair()
        self.app.registry.register(Tool("test.change", "x", {}, lambda: "changed", 2))
        self.script(self.app, [{"tool": "test.change", "args": {}}, {"final": "ok"}])
        self.phone.signed("POST", "/api/ask", {"text": "change it"})
        self.assertTrue(wait_for(lambda: self.rc.approvals.pending(dev)))
        self.app.guardian.emergency_stop("test")
        self.assertEqual(self.rc.approvals.pending(dev), [])
        self.assertTrue(audit_kinds(self.app, "remote_approvals_denied"))


# ------------------------------------------------------------------ Telegram bridge shares devices + bound approvals
class TelegramHardening(PMCase):
    CHAT = 4242

    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.sent = []
        self.app.phone._call = lambda method, params, timeout=35: (self.sent.append((method, params)), {"ok": True, "result": []})[1]
        self.app.phone.token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        code = self.app.phone.new_pair_code()
        self.msg("/pair " + code)

    def msg(self, text, chat=None):
        chat = chat or self.CHAT
        self.app.phone.handle({"update_id": 1, "message": {"text": text, "chat": {"id": chat, "type": "private"}}})

    def button(self, data, chat=None, frm=None):
        chat = chat or self.CHAT
        self.app.phone.handle({"update_id": 2, "callback_query": {"id": "cb1", "data": data, "from": {"id": frm or chat},
                                                                  "message": {"chat": {"id": chat, "type": "private"}}}})

    def texts(self):
        return [p.get("text", "") for m, p in self.sent if m == "sendMessage"]

    def test_paired_chat_is_a_revocable_device(self):
        ids = [d["id"] for d in self.app.remote.devices()]
        self.assertEqual(ids, [f"tg-{self.CHAT}"])
        self.assertTrue(self.app.remote.revoke(f"tg-{self.CHAT}"))
        self.assertEqual(self.app.phone.chats(), [])
        self.sent.clear()
        self.msg("/status")
        self.assertEqual(self.texts(), [])                                               # silently ignored now

    def test_unpair_command(self):
        self.msg("/unpair")
        self.assertEqual(self.app.phone.chats(), [])

    def test_inline_button_approval_bound_to_request(self):
        from pacman_ai.ext.phone import PhoneApprover
        ap = PhoneApprover(self.app.phone, self.CHAT)
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("v", ap.request(ApprovalRequest("fs.write", "write", 2, "r", args={"path": "a"}))))
        t.start()
        q = wait_for(lambda: [p for m, p in self.sent if m == "sendMessage" and "reply_markup" in p])
        btns = q[0]["reply_markup"]["inline_keyboard"][0]
        allow = btns[0]["callback_data"]
        self.assertLessEqual(len(allow.encode()), 64)                                    # Telegram's callback_data limit
        self.button(allow, chat=777)                                                     # a stranger's button press
        self.button(allow, frm=999)                                                      # forwarded/other sender
        tampered = allow.split(":")
        tampered[2] = "0" * 16
        self.button(":".join(tampered))                                                  # different action digest
        self.assertTrue(t.is_alive())
        self.button(allow)
        t.join(5)
        self.assertTrue(res["v"])
        self.assertEqual(audit_kinds(self.app, "remote_approval")[-1]["data"]["device"], f"tg-{self.CHAT}")

    def test_terminal_from_telegram_blocked_without_prompt(self):
        from pacman_ai.ext.phone import PhoneApprover
        r = self.app.registry.call("terminal.run", {"command": "whoami"}, CallContext(approver=PhoneApprover(self.app.phone, self.CHAT), source="phone"))
        self.assertTrue(r.denied)
        self.assertFalse([p for m, p in self.sent if "reply_markup" in p])
        d = [e for e in audit_kinds(self.app, "tool_denied") if e["data"]["tool"] == "terminal.run"][-1]
        self.assertEqual(d["data"]["device"], f"tg-{self.CHAT}")

    def test_stop_cancels_and_blocks_new_requests(self):
        self.msg("/stop")
        self.assertTrue(self.app.guardian.estopped)
        self.sent.clear()
        self.msg("open notepad")
        self.assertIn("Resume at the PC", self.texts()[-1])

    def test_panic_unpairs_everything(self):
        self.msg("/panic")
        self.assertTrue(self.app.guardian.estopped)
        self.assertEqual(self.app.phone.chats(), [])
        self.assertEqual(self.app.remote.devices(), [])


if __name__ == "__main__":
    unittest.main()
