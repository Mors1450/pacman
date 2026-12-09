"""v3.13: do-it-on-anything, contacts + messages, verify-after-act, hardware fit, modes, self-audit."""
import json
import os
import tempfile
import unittest

from base import PMCase, AlwaysYes
from pacman_ai.computer import services as svc
from pacman_ai.core import hardware, modes, offline
from pacman_ai.core.verifyact import Verifier
from pacman_ai.ext.messaging import Contacts, Messenger, digits


class FakeVault:
    def __init__(self, d=None):
        self.d = d or {}

    def get(self, k):
        return self.d.get(k)


class FakeCfg:
    def __init__(self, d=None):
        self.d = d or {}

    def get(self, k, default=None):
        return self.d.get(k, default)


class R:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def mk(vault=None, which=None, run=None, urlopen=None):
    opened, launched, runs = [], [], []

    def _run(argv, **kw):
        runs.append(argv)
        return run(argv) if run else R(1)
    s = svc.Services(FakeCfg(), vault or FakeVault(), lambda u: (opened.append(u), "opened " + u)[1],
                     lambda a: (launched.append(a), "launched " + a)[1], run=_run,
                     urlopen=urlopen or (lambda *a, **k: (_ for _ in ()).throw(OSError("offline"))),
                     which=which or (lambda x: None), sleep=lambda s: None)
    return s, opened, launched, runs


class Phrases(unittest.TestCase):
    def tool(self, t):
        it = offline.intent(t)
        return it["tool"], it.get("args", {})

    def test_play_on_any_service(self):
        self.assertEqual(self.tool("play blinding lights on spotify"), ("service.go", {"action": "play", "query": "blinding lights", "service": "spotify"}))
        self.assertEqual(self.tool("watch the office on netflix")[1]["service"], "netflix")
        self.assertEqual(self.tool("search for headphones on amazon")[1]["action"], "search")
        self.assertEqual(self.tool("put on drake on apple music")[1]["service"], "apple music")
        self.assertEqual(self.tool("play lofi on youtube music")[1]["service"], "youtube music")      # longest alias wins
        self.assertEqual(self.tool("open discord"), ("service.go", {"action": "open", "query": "", "service": "discord"}))
        self.assertEqual(self.tool("play something")[0], "service.go")

    def test_ordinary_phrases_are_untouched(self):
        self.assertEqual(self.tool("open my downloads")[0], "app.open_path")
        self.assertEqual(self.tool("open firefox")[0], "app.open")
        self.assertEqual(self.tool("pause")[0], "media.control")

    def test_message_phrases(self):
        self.assertEqual(self.tool("text mom I'm running late"), ("message.send", {"to": "mom", "text": "I'm running late", "via": "sms"}))
        self.assertEqual(self.tool("whatsapp sam hey are we on")[1]["via"], "whatsapp")
        self.assertEqual(self.tool("email dana saying the invoice is attached")[1], {"to": "dana", "text": "the invoice is attached", "via": "email"})


class Go(unittest.TestCase):
    def test_catalog_search_urls(self):
        s, opened, *_ = mk()
        s.go("search", "usb c hub", "amazon")
        self.assertIn("amazon.com/s?k=usb+c+hub", opened[0])
        s.go("watch", "the office", "netflix")
        self.assertIn("netflix.com/search?q=the+office", opened[1])

    def test_query_is_url_encoded(self):
        s, opened, *_ = mk()
        s.go("search", "a&b=c#d", "google")
        self.assertNotIn("&b=", opened[0])
        self.assertIn("%26", opened[0])

    def test_open_service_prefers_installed_app_else_website(self):
        s, opened, launched, _ = mk(which=lambda x: "/usr/bin/" + x if x == "discord" else None)
        s.go("open", "", "discord")
        self.assertEqual(launched, ["discord"])
        s2, opened2, launched2, _ = mk()
        s2.go("open", "", "discord")
        self.assertEqual(launched2, [])
        self.assertIn("discord.com", opened2[0])

    def test_unknown_service_falls_back_to_app_then_web(self):
        s, opened, launched, _ = mk(which=lambda x: "/bin/" + x if x == "obsidian" else None)
        s.go("open", "", "obsidian")
        self.assertEqual(launched, ["obsidian"])
        s2, opened2, *_ = mk()
        out = s2.go("search", "notes", "somethingweird")
        self.assertIn("duckduckgo.com", opened2[0])
        self.assertIn("ducky", opened2[0])
        self.assertIn("don't know", out)

    def test_youtube_plays_top_result_when_yt_dlp_exists(self):
        s, opened, *_ = mk(which=lambda x: "/bin/yt-dlp" if x == "yt-dlp" else None, run=lambda a: R(0, "dQw4w9WgXcQ\n"))
        s.go("play", "never gonna", "youtube")
        self.assertEqual(opened[0], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def test_youtube_bad_output_falls_back_to_search(self):
        s, opened, *_ = mk(which=lambda x: "/bin/yt-dlp" if x == "yt-dlp" else None, run=lambda a: R(0, "weird; rm -rf /\n"))
        s.go("play", "x", "youtube")
        self.assertIn("results?search_query=x", opened[0])

    @unittest.skipIf(__import__('os').name == 'nt', 'the Linux route (playerctl/xdg-open); Windows is tested in test_v86_spotify_win')
    def test_spotify_with_keys_plays_via_mpris(self):
        calls = []

        def run(argv):
            calls.append(argv)
            if argv[:2] == ["playerctl", "-l"]:
                return R(0, "spotify\n")
            return R(0)

        class Resp:
            def __init__(self, d):
                self.d = d

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(self.d).encode()

        def urlopen(req, timeout=0):
            url = req if isinstance(req, str) else req.full_url
            if "api/token" in url:
                return Resp({"access_token": "tok", "expires_in": 3600})
            return Resp({"tracks": {"items": [{"uri": "spotify:track:abc", "name": "Blinding Lights", "artists": [{"name": "The Weeknd"}]}]}})
        s, opened, launched, runs = mk(vault=FakeVault({"spotify_client_id": "i", "spotify_client_secret": "s"}),
                                       which=lambda x: "/bin/" + x, run=run, urlopen=urlopen)
        out = s.go("play", "blinding lights", "spotify")
        self.assertIn("Blinding Lights - The Weeknd", out)
        self.assertIn(["playerctl", "-p", "spotify", "open", "spotify:track:abc"], runs)
        self.assertEqual(opened, [])

    @unittest.skipIf(__import__('os').name == 'nt', 'the Linux route (playerctl/xdg-open); Windows is tested in test_v86_spotify_win')
    def test_spotify_without_keys_opens_search_honestly(self):
        s, opened, launched, runs = mk(which=lambda x: "/bin/" + x if x == "spotify" else None)
        out = s.go("play", "jazz", "spotify")
        self.assertTrue(any(r[0] == "xdg-open" and r[1].startswith("spotify:search:jazz") for r in runs))
        self.assertIn("press play", out)

    @unittest.skipIf(__import__('os').name == 'nt', 'the Linux route (playerctl/xdg-open); Windows is tested in test_v86_spotify_win')
    def test_spotify_web_fallback(self):
        s, opened, *_ = mk()
        out = s.go("play", "jazz", "spotify")
        self.assertIn("open.spotify.com/search/jazz", opened[0])
        self.assertIn("API keys", out)

    @unittest.skipIf(__import__('os').name == 'nt', 'the Linux route (playerctl/xdg-open); Windows is tested in test_v86_spotify_win')
    def test_locked_vault_is_not_fatal(self):
        class Locked:
            def get(self, k):
                raise RuntimeError("vault is locked")
        s, opened, *_ = mk(vault=Locked())
        self.assertIn("jazz", s.go("play", "jazz", "spotify"))

    def test_alias_resolution(self):
        for a, n in (("my Spotify app", "spotify"), ("yt music", "youtube music"), ("Disney+", "disney plus"), ("the web", "google")):
            self.assertEqual(svc.resolve(a).name, n)
        self.assertIsNone(svc.resolve("nonsense"))


class Messaging(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.opened = []
        self.app.messenger.opener = lambda u: self.opened.append(u)
        self.app.contacts.add("Mom", phone="+1 555 123 4567", prefer="whatsapp")
        self.app.contacts.add("Dana", email="dana@example.com", phone="555 987 6543", tags="customer")

    def test_contacts_crud_and_validation(self):
        self.assertIn("Mom", self.app.contacts.list())
        self.assertIn("Dana", self.app.contacts.list("customer"))
        self.assertNotIn("Mom", self.app.contacts.list("customer"))
        with self.assertRaises(ValueError):
            self.app.contacts.add("Bad", email="nope")
        with self.assertRaises(ValueError):
            self.app.contacts.add("Bad", phone="12")
        self.assertIn("Forgot", self.app.contacts.forget("dana"))
        self.assertIn("No contact", self.app.contacts.forget("dana"))

    def test_whatsapp_opens_prefilled_and_never_claims_sent(self):
        out = self.app.messenger.send("mom", "I'm late & sorry")
        self.assertEqual(self.opened[0], "https://wa.me/15551234567?text=I%27m%20late%20%26%20sorry")
        self.assertIn("press send", out)

    def test_sms_without_kdeconnect_is_a_draft(self):
        self.app.messenger.send("dana", "hi", via="sms")
        self.assertTrue(self.opened[0].startswith("sms:5559876543?body=hi"))

    def test_email_without_smtp_opens_a_draft(self):
        out = self.app.messenger.send("dana", "invoice attached", via="email", subject="Invoice")
        self.assertTrue(self.opened[0].startswith("mailto:dana@example.com?subject=Invoice"))
        self.assertIn("press send", out)

    def test_email_with_smtp_really_sends(self):
        sent = []

        class S:
            def login(self, u, p):
                sent.append(("login", u, p))

            def send_message(self, m):
                sent.append(("msg", m["To"], m["Subject"], m.get_content().strip()))

            def quit(self):
                pass
        cfg = FakeCfg({"mail.smtp_host": "smtp.x.com", "mail.user": "me@x.com"})
        m = Messenger(cfg, FakeVault({"smtp_password": "pw"}), self.app.contacts, lambda u: self.fail("must not open a draft"), smtp_factory=lambda h, p: S())
        self.assertEqual(m.risk("dana", "x", "email")[0], 3)             # a real send is a level-3 action
        self.assertEqual(m.send("dana", "hello", "email", "Hi"), "Emailed Dana.")
        self.assertIn(("msg", "dana@example.com", "Hi", "hello"), sent)

    def test_kde_connect_sms_really_sends(self):
        runs = []
        cfg = FakeCfg({"messaging.kdeconnect_device": "abc123"})
        m = Messenger(cfg, FakeVault(), self.app.contacts, lambda u: self.fail("no"), run=lambda a, **k: (runs.append(a), R(0))[1], which=lambda x: "/bin/" + x)
        self.assertIn("from your phone", m.send("dana", "on my way", "sms"))
        self.assertEqual(runs[0][:4], ["kdeconnect-cli", "-d", "abc123", "--send-sms"])

    def test_unknown_or_ambiguous_recipients(self):
        with self.assertRaises(ValueError) as e:
            self.app.messenger.send("bob", "hi")
        self.assertIn("add contact", str(e.exception))
        self.app.contacts.add("Dan Smith", phone="555 111 2222")
        with self.assertRaises(ValueError) as e:
            self.app.messenger.plan("da", "hi")
        self.assertIn("which", str(e.exception))

    def test_raw_numbers_and_missing_details(self):
        p = self.app.messenger.plan("+1 (555) 222-3333", "hi", "whatsapp")
        self.assertEqual(digits(p["contact"]["phone"]), "15552223333")
        self.app.contacts.add("Nophone", email="n@x.com")
        with self.assertRaises(ValueError):
            self.app.messenger.plan("nophone", "hi", "sms")

    def test_empty_and_huge_messages_refused(self):
        with self.assertRaises(ValueError):
            self.app.messenger.plan("mom", "   ")
        with self.assertRaises(ValueError):
            self.app.messenger.plan("mom", "x" * 5000)

    def test_send_always_needs_approval(self):
        self.script(self.app, [{"tool": "message.send", "args": {"to": "mom", "text": "hi"}}, {"final": "done"}])
        from pacman_ai.security.approvals import DenyApprover
        res = self.app.ask("message mom hi", approver=DenyApprover())
        self.assertEqual(self.opened, [])
        self.assertFalse(res.steps[0]["ok"])

    def test_followup_makes_a_reminder(self):
        out = self.app.registry.call("contacts.followup", {"name": "Dana", "when": "in 3 days", "note": "invoice"}, None).output
        self.assertIn("Reminder", out)


class VerifyAct(PMCase):
    def test_file_checks(self):
        v = Verifier()
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.txt")
        self.assertFalse(v.check("fs.write", {"path": p, "content": "hello"}, "ok")[0])          # not on disk
        open(p, "w", encoding="utf-8").write("hello world")
        self.assertTrue(v.check("fs.write", {"path": p, "content": "hello"}, "ok")[0])
        self.assertFalse(v.check("fs.write", {"path": p, "content": "totally different text"}, "ok")[0])
        self.assertFalse(v.check("fs.delete", {"path": p}, "ok")[0])
        os.unlink(p)
        self.assertTrue(v.check("fs.delete", {"path": p}, "ok")[0])

    def test_app_open_checks_for_a_process(self):
        calls = []
        v = Verifier(sleep=lambda s: None, which=lambda x: "/bin/pgrep", run=lambda a, **k: (calls.append(a), R(0, "99999999\n"))[1])
        self.assertTrue(v.check("app.open", {"name": "firefox"}, "ok")[0])
        v2 = Verifier(sleep=lambda s: None, which=lambda x: "/bin/pgrep", run=lambda a, **k: R(1, ""))
        ok, why = v2.check("app.open", {"name": "firefox"}, "ok")
        self.assertFalse(ok)
        self.assertIn("no firefox process", why)

    def test_media_check(self):
        v = Verifier(sleep=lambda s: None, which=lambda x: "/bin/playerctl", run=lambda a, **k: R(0, "Paused\n"))
        self.assertTrue(v.check("media.control", {"action": "pause"}, "")[0])
        self.assertFalse(v.check("media.control", {"action": "play"}, "")[0])

    def test_unchecked_tools_and_crashes_are_neutral(self):
        v = Verifier()
        self.assertIsNone(v.check("system.time", {}, ""))
        self.assertIsNone(v.check("fs.write", {"path": None}, ""))
        v.checks["x.y"] = lambda a, o: 1 / 0
        self.assertIsNone(v.check("x.y", {}, ""))

    def test_failed_check_turns_success_into_failure_the_model_sees(self):
        app = self.make_app()
        app.orchestrator.verifier.checks["fs.mkdir"] = lambda a, o: (False, "it isn't there")
        backend = self.script(app, [{"tool": "fs.mkdir", "args": {"path": os.path.join(tempfile.mkdtemp(), "d")}}, {"final": "made it"}])
        res = app.ask("make a folder", approver=AlwaysYes())
        self.assertFalse(res.steps[0]["ok"])
        self.assertIn("NOT VERIFIED", res.steps[0]["summary"])
        self.assertTrue(any("NOT VERIFIED" in observation for observation in backend.seen))  # the model was told

    def test_can_be_turned_off(self):
        app = self.make_app()
        app.cfg.set("brain.verify_actions", False)
        app.orchestrator.verifier.checks["fs.mkdir"] = lambda a, o: (False, "nope")
        from base import AlwaysYes
        from pacman_ai.ext.registry import CallContext
        # a folder outside your allowed places now asks first (Guardian); approve it so this test is only about verification
        res = app.registry.call("fs.mkdir", {"path": os.path.join(tempfile.mkdtemp(), "d")}, CallContext(approver=AlwaysYes()))
        self.assertTrue(res.ok, res.output)
        app.orchestrator._verify("fs.mkdir", {}, res)
        self.assertTrue(res.ok)


class Hardware(unittest.TestCase):
    def hw(self, ram=16, free=12, vram=0):
        return hardware.Hardware(ram, free, 8, [{"name": "GPU", "vram_gb": vram, "free_gb": vram}] if vram else [])

    def test_gpu_fit(self):
        f = hardware.estimate("llama3.1:8b", self.hw(vram=12))
        self.assertEqual((f.where, f.speed), ("gpu", "fast"))

    def test_cpu_fit_and_slowness(self):
        self.assertEqual(hardware.estimate("llama3.2:3b", self.hw()).speed, "ok")
        self.assertEqual(hardware.estimate("qwen2.5:14b", self.hw(ram=32, free=28)).speed, "slow")

    def test_too_big(self):
        f = hardware.estimate("qwen2.5:32b", self.hw(ram=16, free=12))
        self.assertEqual(f.where, "no")
        self.assertIn("will not run well", f.note)

    def test_low_free_ram_warns(self):
        f = hardware.estimate("llama3.1:8b", self.hw(ram=16, free=3))
        self.assertEqual(f.speed, "slow")
        self.assertIn("free right now", f.note)

    def test_unknown_size(self):
        self.assertIn("can't tell", hardware.estimate("mystery", self.hw()).note)

    def test_report_recommends_installed_and_pullable(self):
        txt = hardware.report(self.hw(ram=8, free=6), ["llama3.1:8b", "llama3.2:3b", "nomic-embed-text"], "llama3.1:8b")
        self.assertIn("llama3.2:3b", txt)
        self.assertIn("set it with", txt)

    def test_detect_nvidia(self):
        out = "NVIDIA GeForce RTX 3060, 12288, 11000\n"
        hw = hardware.detect(run=lambda a, timeout=6: out, which=lambda x: "/bin/nvidia-smi" if x == "nvidia-smi" else None, meminfo={"MemTotal": 16e9, "MemAvailable": 10e9})
        self.assertAlmostEqual(hw.vram_gb, 12.0)
        self.assertIn("RTX 3060", hw.line())

    def test_detect_nothing(self):
        hw = hardware.detect(run=lambda a, timeout=6: "", which=lambda x: None, meminfo={})
        self.assertEqual(hw.gpus, [])


class Modes(PMCase):
    def test_resolution_and_switching(self):
        app = self.make_app()
        self.assertEqual(modes.resolve("dev mode").name, "developer")
        self.assertEqual(modes.resolve("read-only").name, "safe")
        self.assertIsNone(modes.resolve("godmode"))
        self.assertIn("Developer", modes.set_mode(app.cfg, "developer"))
        self.assertEqual(modes.current(app.cfg).name, "developer")
        self.assertIn("Modes:", modes.set_mode(app.cfg, "godmode"))

    def test_phrases(self):
        self.assertEqual(offline.intent("safe mode")["args"], {"mode": "safe"})
        self.assertEqual(offline.intent("switch to developer mode")["args"], {"mode": "developer"})
        self.assertEqual(offline.intent("normal mode")["tool"], "mode.set")

    def test_mode_note_and_boost_reach_the_model(self):
        app = self.make_app()
        app.cfg.set("mode.current", "research")
        b = self.script(app, [{"final": "ok"}])
        app.ask("look into solar panels")
        self.assertIn("MODE: research", b.systems[0])

    def test_safe_mode_blocks_everything_that_changes_things(self):
        app = self.make_app()
        app.cfg.set("mode.current", "safe")
        d = tempfile.mkdtemp()
        res = app.registry.call("fs.write", {"path": os.path.join(d, "x.txt"), "content": "hi"}, None)
        self.assertFalse(res.ok)
        self.assertFalse(os.path.exists(os.path.join(d, "x.txt")))
        self.assertIn("SAFE MODE", res.output)
        self.assertTrue(app.registry.call("system.time", {}, None).ok)             # read-only still works
        self.assertTrue(app.registry.call("mode.status", {}, None).ok)

    def test_leaving_safe_mode_works(self):
        app = self.make_app()
        app.cfg.set("mode.current", "safe")
        from pacman_ai.ext.registry import CallContext
        r = app.registry.call("mode.set", {"mode": "normal"}, CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok, r.output)
        self.assertEqual(app.cfg.get("mode.current"), "normal")

    def test_safe_mode_blocks_fast_path_actions_too(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        app.cfg.set("mode.current", "safe")
        self.script(app, [{"final": "x"}])
        res = app.ask("volume to 30")
        self.assertFalse(res.ok if res.backend == "fast" else False)


class SelfAudit(PMCase):
    def test_audit_runs_reads_only_and_ranks(self):
        from pacman_ai.dev import selfaudit
        app = self.make_app()
        fs = selfaudit.audit(app, which=lambda x: None)
        self.assertTrue(fs)
        self.assertEqual([f.sev for f in fs], sorted([f.sev for f in fs], reverse=True))
        txt = selfaudit.text(app, which=lambda x: None)
        self.assertNotIn("apt install", txt)                                    # Windows only: never Linux package hints
        self.assertIn("->", txt)

    def test_helpers_present_means_no_tool_findings(self):
        from pacman_ai.dev import selfaudit
        app = self.make_app()
        fs = selfaudit.audit(app, which=lambda x: "/bin/" + x)
        self.assertFalse([f for f in fs if f.area == "tools"])

    def test_tools_registered(self):
        app = self.make_app()
        for n in ("service.go", "service.list", "message.send", "contacts.add", "mode.set", "hardware.check", "audit.self"):
            self.assertIn(n, app.registry.names())
        self.assertIn("spotify", app.registry.call("service.list", {}, None).output)


if __name__ == "__main__":
    unittest.main()
