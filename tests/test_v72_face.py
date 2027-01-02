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
            self.assertEqual((st["mood"], st["angle"], st["title"], st["credit"]), ("idle", 75, "Pakman", "Made By ISF Intel Sonic Framework"))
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

    def test_start_with_windows_uses_the_run_key(self):
        """dev.service is the same per-user Run-key switch as Settings > Start with Windows (fake registry: labelled mock)."""
        from pacman_ai.dev import service

        class Reg:
            HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_SZ = 1, 2, 3, 4

            def __init__(self):
                self.vals = {}

            def OpenKey(self, *a):
                reg = self

                class K:
                    def __enter__(self):
                        return self

                    def __exit__(self, *e):
                        return False
                return K()

            def QueryValueEx(self, k, name):
                if name not in self.vals:
                    raise FileNotFoundError(name)
                return self.vals[name], 1

            def SetValueEx(self, k, name, _r, _t, val):
                self.vals[name] = val

            def DeleteValue(self, k, name):
                if name not in self.vals:
                    raise FileNotFoundError(name)
                del self.vals[name]
        r = Reg()
        self.assertEqual(service.status(r)["starts_with_windows"], "no")
        self.assertIn("will start", service.install(r)[0])
        self.assertIn("--background", r.vals["PacMan"])
        self.assertEqual(service.status(r)["starts_with_windows"], "yes")
        self.assertIn("won't start", service.uninstall(r)[0])
        self.assertIn("wasn't", service.uninstall(r)[0])

    def test_plain_pacman_ai_opens_the_windows_app(self):
        from pacman_ai import cli
        calls = []
        with mock.patch("pacman_ai.winapp.launcher.main", lambda argv=None: calls.append(argv) or 0):
            self.assertEqual(cli.main([]), 0)
        self.assertEqual(calls, [[]])
        p = cli.build_parser()
        for gone in ("jarvis", "dashboard", "setup-all"):
            with self.assertRaises(SystemExit):
                p.parse_args([gone])


if __name__ == "__main__":
    unittest.main()
