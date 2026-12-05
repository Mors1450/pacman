import json
import os
import re
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.interface import face as F
from pacman_ai.interface import handsfree as H
from pacman_ai.interface import jarvis as J


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Mood(unittest.TestCase):
    def setUp(self):
        self.c = Clock()
        self.f = F.FaceState(self.c)

    def ev(self, kind, **kw):
        self.f.feed({"kind": kind, **kw})

    def test_idle_to_listening_to_thinking_to_speaking_and_back(self):
        self.assertEqual(self.f.mood(), "idle")
        self.ev("voice_wake")
        self.assertEqual(self.f.mood(), "listening")
        self.ev("voice_heard", text="open my notes")
        self.assertEqual(self.f.mood(), "thinking")
        self.ev("speaking", on=True)
        self.assertEqual(self.f.mood(), "speaking")
        self.ev("speaking", on=False)
        self.ev("answer", text="done", ok=True)
        self.assertEqual(self.f.mood(), "idle")

    def test_listening_times_out_and_thinking_cannot_stick(self):
        self.ev("voice_wake")
        self.c.t += F.LISTEN_SECS + 1
        self.assertEqual(self.f.mood(), "idle")
        self.ev("voice_heard", text="x")
        self.c.t += F.THINK_SECS + 1
        self.assertEqual(self.f.mood(), "idle")
        self.ev("speaking", on=True)
        self.c.t += F.SPEAK_SECS + 1
        self.assertEqual(self.f.mood(), "idle")                     # a lost "speaking off" event can't leave it moving forever

    def test_tools_keep_it_thinking_until_they_finish(self):
        self.ev("tool_start", tool="x")
        self.ev("answer", text="")
        self.assertEqual(self.f.mood(), "thinking")
        self.ev("tool_end", tool="x", ok=True)
        self.ev("answer", text="")
        self.assertEqual(self.f.mood(), "idle")

    def test_asking_beats_speaking_and_stop_beats_everything(self):
        self.ev("speaking", on=True)
        self.ev("approval_request", id=7, summary="delete the folder", level=3)
        self.assertEqual(self.f.mood(), "asking")
        self.assertIn("YES or NO", self.f.snapshot()["caption"])
        self.ev("approval_done", id=7, approved=False)
        self.assertEqual(self.f.mood(), "speaking")
        self.ev("estop", reason="x")
        self.assertEqual(self.f.mood(), "stopped")
        self.assertNotIn("say", self.f.snapshot()["caption"].lower().replace("say yes", ""))   # voice can't lift the stop
        self.assertIn("pacman-ai resume", self.f.snapshot()["caption"])
        self.ev("resume")
        self.assertNotEqual(self.f.mood(), "stopped")

    def test_captions_modes_and_secrets(self):
        self.f.notice = "Not ready: it can't hear you.  Run: pacman-ai doctor"
        self.assertIn("Not ready", self.f.snapshot()["caption"])
        self.f.notice = ""
        self.f.say_caption("the key is sk-ant-api03-" + "A" * 40)
        self.assertEqual(self.f.snapshot("alerts")["caption"], "")
        self.assertNotIn("sk-ant", self.f.snapshot("all")["caption"])
        self.assertEqual(self.f.snapshot("off")["caption"], "")
        self.ev("approval_request", id=1, summary="x", level=2)
        self.assertNotEqual(self.f.snapshot("off")["caption"], "")      # a question is always shown


class Page(PMCase):
    def get(self, url, cookie=None, follow=False):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        op = urllib.request.build_opener(NoRedirect)
        req = urllib.request.Request(url)
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            r = op.open(req, timeout=5)
            return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def test_face_served_only_with_the_token_and_with_strict_headers(self):
        from pacman_ai.interface.hud import HudServer
        app = self.make_app()
        hud = HudServer(app, port=0)
        hud.start()
        try:
            base = f"http://127.0.0.1:{hud.port}"
            self.assertEqual(self.get(base + "/face")[0], 401)
            self.assertEqual(self.get(base + "/api/face")[0], 401)
            code, _b, h = self.get(hud.face_url())
            self.assertEqual((code, h["Location"]), (303, "/face"))           # token -> cookie -> back to /face, not the HUD
            cookie = h["Set-Cookie"].split(";")[0]
            code, body, h = self.get(base + "/face", cookie)
            self.assertEqual(code, 200)
            self.assertIn("script-src 'self'", h["Content-Security-Policy"])
            html = body.decode()
            self.assertEqual(re.findall(r"<script[^>]*>", html), ['<script src="/face.js">'])      # no inline script
            self.assertNotIn("onclick", html)
            js = self.get(base + "/face.js", cookie)[1].decode()
            self.assertIn("requestAnimationFrame", js)
            self.assertIn("rotate", js)
            st = json.loads(self.get(base + "/api/face", cookie)[1])
            self.assertEqual((st["mood"], st["angle"], st["title"], st["credit"]), ("idle", 75, "PacMan", "Made By ISF Intel Sonic Framework"))
            app.bus.publish("speaking", on=True)
            self.assertEqual(json.loads(self.get(base + "/api/face", cookie)[1])["mood"], "speaking")
            app.cfg.set("face.angle", 9999)
            self.assertEqual(json.loads(self.get(base + "/api/face", cookie)[1])["angle"], 180.0)     # clamped
            app.cfg.set("face.angle", "junk")
            self.assertEqual(json.loads(self.get(base + "/api/face", cookie)[1])["angle"], 75)
            self.assertEqual(self.get(base + "/", cookie)[0], 200)                                    # the normal HUD still works
        finally:
            hud.stop()

    def test_nothing_private_in_the_payload(self):
        app = self.make_app()
        app.bus.publish("voice_heard", text="my password is hunter2")
        app.bus.publish("answer", text="secret answer", ok=True)
        blob = json.dumps(app.face.snapshot("all"))
        self.assertNotIn("hunter2", blob)
        self.assertNotIn("secret answer", blob)


class Words(unittest.TestCase):
    def test_classify(self):
        c = H.classify
        for t in ("yes", "Yeah.", "okay", "go ahead", "do it", "sure thing"):
            self.assertEqual(c(t, 2), "yes", t)
        for t in ("no", "nope", "cancel", "don't", "never mind", "stop"):
            self.assertEqual(c(t, 2), "no", t)
        self.assertEqual(c("yes", 3), "need_strong")
        self.assertEqual(c("approve it", 3), "yes")
        self.assertEqual(c("yes confirm", 3), "yes")
        self.assertEqual(c("no", 3), "no")
        for t in ("", "what time is it", "maybe", "yes but not that one", "i said no", "hmm"):
            self.assertNotEqual(c(t, 2), "yes", t)
        self.assertEqual(c("yes but don't delete anything", 2), "unclear")


class Req:
    def __init__(self, id, level=2, tool="terminal.run", summary="run ls"):
        self.id, self.level, self.tool, self.summary, self.result = id, level, tool, summary, None


class Broker:
    def __init__(self):
        self.reqs, self.resolved = [], []

    def pending(self):
        return list(self.reqs)

    def resolve(self, i, ok, remember=False):
        self.resolved.append((i, ok))
        self.reqs = [r for r in self.reqs if r.id != i]
        return True


class Voice:
    def __init__(self, listening=True):
        self.listening, self.said = listening, []

    def speak(self, text, follow=True, **k):
        self.said.append((text, follow))


class Cfg(dict):
    def get(self, k, d=None):
        return super().get(k, d)


class Approve(PMCase):
    def build(self, listening=True, **cfg):
        self.bus = self.make_app().bus
        self.voice = Voice(listening)
        self.broker = Broker()
        self.audit = mock.Mock()
        self.cfg = Cfg(cfg)
        return H.VoiceApprover(self.broker, lambda: self.voice, self.cfg, self.bus, self.audit)

    def ask(self, va, **kw):
        r = Req(**kw)
        self.broker.reqs.append(r)
        self.bus.publish("approval_request", id=r.id, tool=r.tool, summary=r.summary, level=r.level, reason="x")
        return r

    def test_question_is_spoken_and_yes_approves(self):
        va = self.build()
        self.ask(va, id=1, summary="run ls")
        self.assertIn("Say yes or no", self.voice.said[0][0])
        self.assertTrue(self.voice.said[0][1])                            # follow-up window: no wake word needed for the answer
        self.assertTrue(va.handle("yes"))
        self.assertEqual(self.broker.resolved, [(1, True)])
        self.assertEqual(self.voice.said[-1][0], "Okay.")
        self.audit.log.assert_called()

    def test_no_refuses_and_silence_is_not_a_yes(self):
        va = self.build()
        self.ask(va, id=1)
        self.assertTrue(va.handle("no"))
        self.assertEqual(self.broker.resolved, [(1, False)])
        self.assertEqual(self.voice.said[-1][0], "Cancelled.")

    def test_high_risk_needs_the_word_approve(self):
        va = self.build()
        self.ask(va, id=2, level=3, summary="delete the old backups")
        self.assertIn("high risk", self.voice.said[0][0])
        self.assertTrue(va.handle("yes"))
        self.assertEqual(self.broker.resolved, [])                         # a plain yes did NOT approve it
        self.assertIn("approve", self.voice.said[-1][0])
        self.assertTrue(va.handle("approve it"))
        self.assertEqual(self.broker.resolved, [(2, True)])

    def test_mumbles_get_asked_again_but_a_new_request_is_not_swallowed(self):
        va = self.build()
        self.ask(va, id=1)
        self.assertTrue(va.handle("hmm maybe"))
        self.assertEqual(self.broker.resolved, [])
        self.assertIn("yes or no", self.voice.said[-1][0].lower())
        self.assertFalse(va.handle("open my notes and read me the first three lines please"))   # goes to the brain as a normal command
        self.assertEqual(len(self.broker.reqs), 1)                                             # the question is still waiting

    def test_only_questions_it_actually_asked_aloud_can_be_answered(self):
        va = self.build(listening=False)
        self.ask(va, id=1)
        self.assertEqual(self.voice.said, [])                              # mic not listening: no spoken question...
        self.assertFalse(va.handle("yes"))                                 # ...and a stray "yes" approves nothing
        self.assertEqual(self.broker.resolved, [])

    def test_can_be_turned_off(self):
        va = self.build(**{"voice.approve_by_voice": False})
        self.ask(va, id=1)
        self.assertEqual(self.voice.said, [])
        self.assertFalse(va.handle("yes"))

    def test_oldest_question_first(self):
        va = self.build()
        self.ask(va, id=1)
        self.ask(va, id=2)
        va.handle("yes")
        self.assertEqual(self.broker.resolved, [(1, True)])

    def test_secrets_are_not_spoken(self):
        va = self.build()
        self.ask(va, id=1, summary="curl -H 'Authorization: Bearer sk-ant-api03-" + "A" * 40 + "'")
        self.assertNotIn("sk-ant", self.voice.said[0][0])

    def test_wired_in_the_app_before_the_brain(self):
        app = self.make_app()
        called = []
        app.voiceapprove.handle = lambda t: called.append(t) or True
        app.voice_sink = lambda t: called.append("brain")
        app._on_voice_text("yes")
        self.assertEqual(called, ["yes"])


class Narrate(PMCase):
    def build(self, **cfg):
        self.bus = self.make_app().bus
        self.voice = Voice()
        self.c = Clock()
        n = H.Narrator(Cfg(cfg), lambda: self.voice, self.bus, gap=6.0, now=self.c)
        n.active = True
        return n

    def start(self, level=2, desc="Run a shell command and return its output", **kw):
        self.bus.publish("tool_start", tool="terminal.run", summary="terminal.run {'command': 'cat ~/.ssh/id_rsa'}", level=level, desc=desc, **kw)

    def test_speaks_description_not_arguments_and_skips_reading(self):
        self.build()
        self.start(level=0)
        self.assertEqual(self.voice.said, [])
        self.start(level=2)
        self.assertEqual(len(self.voice.said), 1)
        self.assertTrue(self.voice.said[0][0].startswith("Working: run a shell command"))
        self.assertNotIn("ssh", self.voice.said[0][0])
        self.assertFalse(self.voice.said[0][1])

    def test_rate_limited_and_off_unless_active(self):
        n = self.build()
        self.start()
        self.start()
        self.assertEqual(len(self.voice.said), 1)
        self.c.t += 7
        self.start()
        self.assertEqual(len(self.voice.said), 2)
        n.active = False
        self.c.t += 7
        self.start()
        self.assertEqual(len(self.voice.said), 2)

    def test_config_switch_and_silent_mic(self):
        self.build(**{"voice.narrate": False})
        self.start()
        self.assertEqual(self.voice.said, [])
        self.build()
        self.voice.listening = False
        self.start()
        self.assertEqual(self.voice.said, [])


class Launch(PMCase):
    def test_browser_choice_and_command(self):
        have = {"chromium": "/usr/bin/chromium", "firefox": "/usr/bin/firefox"}
        self.assertEqual(J.find_browser("", which=have.get), ("chromium", "/usr/bin/chromium"))
        self.assertEqual(J.find_browser("", which={"firefox": "/usr/bin/firefox"}.get), ("firefox", "/usr/bin/firefox"))
        self.assertIsNone(J.find_browser("", which=lambda n: None))
        self.assertEqual(J.find_browser("firefox", which=have.get)[0], "firefox")
        c = J.browser_command("chromium", "/usr/bin/chromium", "http://127.0.0.1:1/face?token=t", "/tmp/p", True, root=False)
        self.assertIn("--kiosk", c)
        self.assertIn("--app=http://127.0.0.1:1/face?token=t", c)
        self.assertIn("--user-data-dir=/tmp/p", c)
        self.assertNotIn("--no-sandbox", c)
        self.assertIn("--no-sandbox", J.browser_command("chromium", "x", "u", "/p", True, root=True))
        self.assertNotIn("--kiosk", J.browser_command("chromium", "x", "u", "/p", False, root=False))
        f = J.browser_command("firefox", "/usr/bin/firefox", "u", "/tmp/p", True, root=False)
        self.assertEqual(f[:4], ["/usr/bin/firefox", "--no-remote", "--profile", "/tmp/p"])
        self.assertIn("--kiosk", f)

    def test_preflight_lists_what_blocks_it(self):
        app = self.make_app()
        probs = J.preflight(app, browser=None, display=False, daemon_active=True)
        text = " ".join(p.what for p in probs)
        self.assertIn("browser", text)
        self.assertIn("graphical desktop", text)
        self.assertIn("background service", text)
        self.assertTrue(any(p.blocking for p in probs))
        self.assertTrue(all(p.fix for p in probs))
        self.assertIn("Not ready", J.notice_for(probs))
        self.assertEqual(J.notice_for([J.Problem(False, "tip", "x")]), "")

    def test_open_mic_without_speaker_check_is_flagged(self):
        app = self.make_app()
        app.cfg.set("voice.open_mic", True)
        probs = J.preflight(app, browser=("chromium", "/x"), display=True)
        self.assertTrue(any("open mic" in p.what for p in probs))
        app.cfg.set("voice.speaker_mode", "soft")
        self.assertFalse(any("open mic" in p.what for p in J.preflight(app, browser=("chromium", "/x"), display=True)))

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_one_copy_at_a_time(self):
        self.assertIsNone(J.running_pid())
        self.assertTrue(J.claim_pid())
        J.pid_file().write_text(str(os.getpid()), encoding="utf-8")
        self.assertIsNone(J.running_pid())                                 # this test process isn't "jarvis": stale files are ignored
        J.release_pid()
        self.assertFalse(J.pid_file().exists())
        self.assertIn("isn't running", J.stop_running())

    def test_screen_size_parsing_and_fullscreen_flags(self):
        self.assertEqual(J.parse_size("Screen 0: minimum 8 x 8, current 1920 x 1080, maximum 32767 x 32767"), (1920, 1080))
        self.assertEqual(J.parse_size("  dimensions:    2560x1440 pixels (677x381 millimeters)"), (2560, 1440))
        self.assertIsNone(J.parse_size("nothing"))

        class R:
            def __init__(self, out):
                self.stdout = out
        outs = {"xdotool": "1366 768\n"}
        self.assertEqual(J.screen_size(lambda cmd, **k: R(outs.get(cmd[0], ""))), (1366, 768))
        self.assertIsNone(J.screen_size(lambda cmd, **k: R("")))
        c = J.browser_command("chromium", "x", "u", "/p", True, root=False, size=(1920, 1080))
        self.assertIn("--window-size=1920,1080", c)
        self.assertIn("--window-position=0,0", c)
        self.assertNotIn("--window-size=1920,1080", J.browser_command("chromium", "x", "u", "/p", False, root=False, size=(1920, 1080)))

    def test_display_detection(self):
        self.assertTrue(J.have_display({"DISPLAY": ":0"}))
        self.assertTrue(J.have_display({"WAYLAND_DISPLAY": "w"}))
        self.assertFalse(J.have_display({}))

    def test_run_wires_everything_and_cleans_up(self):
        app = self.make_app()
        opened = []

        class Proc:
            def poll(self):
                return None

            def terminate(self):
                opened.append("terminated")
        app.start_voice = lambda: "voice unavailable: test"
        app.start_services = lambda **k: None
        app.quit_event.set()                                                # quit right away
        lines = []
        with mock.patch.object(J, "find_browser", return_value=("chromium", "/usr/bin/chromium")), \
                mock.patch.object(J, "have_display", return_value=True), mock.patch.object(J, "_daemon_active", return_value=False):
            rc = J.run(app, open_mic=True, say=lines.append, popen=lambda cmd, **k: (opened.append(cmd), Proc())[1])
        self.assertEqual(rc, 0)
        self.assertTrue(app.cfg.get("voice.open_mic"))
        self.assertIn("--kiosk", opened[0])
        self.assertIn("/face?token=", " ".join(opened[0]))
        self.assertEqual(opened[-1], "terminated")
        self.assertFalse(J.pid_file().exists())
        self.assertIn("Not ready", app.face.notice)                         # no mic in the test box: shown on the screen itself

    def test_second_copy_refuses(self):
        app = self.make_app()
        with mock.patch.object(J, "running_pid", return_value=4242):
            self.assertEqual(J.run(app, say=lambda t: None), 1)


class Wiring(PMCase):
    def test_quit_phrases_and_guests(self):
        I = offline.intent
        for p in ("quit pacman", "shut down pacman", "goodbye pac man", "exit pacman"):
            self.assertEqual(I(p)["tool"], "pacman.quit", p)
        self.assertNotEqual((I("shut down the computer") or {}).get("tool"), "pacman.quit")
        from pacman_ai.security.voiceprint import GUEST_TOOLS
        self.assertNotIn("pacman.quit", GUEST_TOOLS)
        app = self.make_app()
        app.registry.get("pacman.quit").fn()
        self.assertTrue(app.quit_event.is_set())

    def test_open_mic_means_no_wake_word_needed(self):
        from pacman_ai.interface.voice import Voice as V
        v = V(Cfg({"voice.open_mic": True}), lambda t: None)
        self.assertTrue(v.hot_active())
        self.assertFalse(V(Cfg({}), lambda t: None).hot_active())

    def test_voice_publishes_speaking_events(self):
        from pacman_ai.interface.voice import Voice as V
        bus = self.make_app().bus
        seen = []
        bus.subscribe(lambda e: seen.append(e["on"]) if e["kind"] == "speaking" else None)
        v = V(Cfg({}), lambda t: None, bus)
        v._say_now = lambda s: None
        v._q.put((v._gen, "Hello there.", True, False))
        v._speaker_loop_once = None
        import threading
        t = threading.Thread(target=v._speaker_loop, daemon=True)
        t.start()
        t.join(2.0)
        import time as _t
        for _ in range(30):
            if False in seen:
                break
            _t.sleep(0.1)
        self.assertEqual(seen[:2], [True, False])

    def test_login_autostart_file(self):
        from pacman_ai.dev import service
        home = Path(tempfile.mkdtemp())
        lines = service.install_jarvis_autostart(bin_path="/usr/local/bin/pacman-ai", home=home)
        f = home / ".config/autostart" / service.JARVIS_DESKTOP
        txt = f.read_text(encoding="utf-8")
        self.assertIn("Exec=/usr/local/bin/pacman-ai jarvis", txt)
        self.assertIn("X-GNOME-Autostart-enabled=true", txt)
        self.assertTrue(lines)
        self.assertIn("removed", service.remove_jarvis_autostart(home)[0])
        self.assertIn("wasn't", service.remove_jarvis_autostart(home)[0])

    def test_plain_pacman_ai_opens_the_face_when_there_is_a_screen(self):
        from pacman_ai import cli
        calls = []
        with mock.patch.object(cli, "cmd_jarvis", lambda a: calls.append("jarvis") or 0), \
                mock.patch.object(cli, "cmd_dashboard", lambda a: calls.append("dashboard") or 0), \
                mock.patch.object(cli, "cmd_chat", lambda a: calls.append("chat") or 0), \
                mock.patch("pacman_ai.interface.jarvis.have_display", return_value=True):
            cli.main([])
            self.assertEqual(calls, ["jarvis"])
            from pacman_ai.config import Config
            Config().set("ui.default", "terminal")
            cli.main([])
            self.assertEqual(calls[-1] in ("dashboard", "chat"), True)
        calls.clear()
        with mock.patch.object(cli, "cmd_jarvis", lambda a: calls.append("jarvis") or 0), mock.patch.object(cli, "cmd_chat", lambda a: calls.append("chat") or 0), \
                mock.patch.object(cli, "cmd_dashboard", lambda a: calls.append("dashboard") or 0), mock.patch("pacman_ai.interface.jarvis.have_display", return_value=False):
            cli.main([])
            self.assertNotIn("jarvis", calls)


if __name__ == "__main__":
    unittest.main()
