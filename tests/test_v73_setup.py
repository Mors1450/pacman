import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.core import setup_all as SA
from pacman_ai.ext import keyring as K
from pacman_ai.interface import handsfree as H
from pacman_ai.interface import jarvis as J


class Cfg(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v


class FakeSys(SA.System):
    def __init__(self, have=(), py=(), apt=True, root=False, models=None, ollama_fails=False, daemon="inactive", pull_ok=True):
        self.have, self.py, self.apt, self.root = set(have), set(py), apt, root
        self.models, self.ollama_fails, self.daemon, self.pull_ok = models, ollama_fails, daemon, pull_ok
        self.ran, self.live = [], []

    def which(self, name):
        if name == "apt-get":
            return "/usr/bin/apt-get" if self.apt else None
        return "/usr/bin/" + name if name in self.have else None

    def has_py(self, mod):
        return mod in self.py

    def run(self, cmd, timeout=1800):
        self.ran.append(cmd)
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 0, self.daemon + "\n"
        return 0, ""

    def run_live(self, cmd, timeout=3600):
        self.live.append(cmd)
        if cmd[:2] == ["sh", "-c"]:
            if not self.ollama_fails:
                self.have.add("ollama")
                self.models = []
            return 1 if self.ollama_fails else 0
        if cmd[:2] == ["ollama", "pull"]:
            if self.pull_ok:
                self.models = (self.models or []) + [cmd[2]]
            return 0 if self.pull_ok else 1
        return 0

    def is_root(self):
        return self.root

    def ram_gb(self):
        return 16.0

    def ollama_models(self, url):
        return self.models


EVERYTHING = set(SA.APT.values()) | {"chromium"}
EVERYTHING = {p for p in EVERYTHING if not p.startswith("py:")}


class Voices:
    def __init__(self, rc=0):
        self.rc, self.calls = rc, []

    def run(self, say=print, ask=input, do_pip=True):
        self.calls.append(ask("x"))
        return self.rc


class Mym:
    def __init__(self, rc=0):
        self.rc, self.calls = rc, []

    def build(self, cfg, base=None, adapter=None, say=print):
        self.calls.append(base)
        return self.rc


class Svc:
    JARVIS_DESKTOP = "pacman-jarvis.desktop"

    def __init__(self):
        self.calls = []

    def uninstall(self):
        self.calls.append("uninstall")

    def install_jarvis_autostart(self):
        self.calls.append("autostart")


class Wiz(PMCase):
    def wiz(self, sysm, **kw):
        os.environ["HOME"] = self.home
        c = Cfg({"brain.ollama_url": "http://x"})
        self.voices, self.mym, self.svc = Voices(), Mym(), Svc()
        kw.setdefault("yes", True)
        return SA.Wizard(c, sysm, say=lambda t: None, voice_setup=self.voices, mymodel=self.mym, service=self.svc, integrity=lambda: 12, **kw), c

    def test_missing_packages_logic(self):
        s = FakeSys(have={"arecord"}, py={"PIL"})
        m = SA.missing_packages(s)
        self.assertNotIn("alsa-utils", m)
        self.assertNotIn("python3-pil", m)
        self.assertIn("xdotool", m)
        self.assertIn("chromium", m)                                         # no browser at all
        s.have.add("firefox")
        self.assertNotIn("chromium", SA.missing_packages(s))

    def test_installs_missing_packages_with_sudo_then_retries_singly_on_failure(self):
        s = FakeSys()
        w, _ = self.wiz(s)
        w.s_tools()
        self.assertEqual(s.live[0][:3], ["sudo", "apt-get", "update"])
        self.assertEqual(s.live[1][:4], ["sudo", "apt-get", "install", "-y"])
        self.assertIn("xdotool", s.live[1])
        self.assertEqual(w.r.steps[0].status, "done")
        s2 = FakeSys()
        s2.run_live = lambda cmd, timeout=0: (s2.live.append(cmd), 1 if "zbar-tools" in cmd else 0)[1]
        w2, _ = self.wiz(s2)
        w2.s_tools()
        self.assertEqual(w2.r.steps[0].status, "failed")
        self.assertIn("zbar-tools", w2.r.steps[0].detail)
        self.assertNotIn("alsa-utils", w2.r.steps[0].detail)                # only the one that really failed is reported

    def test_root_needs_no_sudo_and_declining_and_non_debian_are_reported_not_forced(self):
        s = FakeSys(root=True)
        w, _ = self.wiz(s)
        w.s_tools()
        self.assertEqual(s.live[0][0], "apt-get")
        s = FakeSys()
        w, _ = self.wiz(s, yes=False)
        w.ask = lambda q: "n"
        w.s_tools()
        self.assertEqual((w.r.steps[0].status, s.live), ("needs_you", []))
        w, _ = self.wiz(FakeSys(apt=False))
        w.s_tools()
        self.assertEqual(w.r.steps[0].status, "needs_you")

    def test_check_mode_changes_nothing(self):
        s = FakeSys()
        w, c = self.wiz(s, check_only=True)
        rep = w.go()
        self.assertEqual((s.live, self.voices.calls, self.mym.calls, self.svc.calls), ([], [], [], []))
        self.assertFalse(rep.ok)
        self.assertIn("missing", rep.text())
        self.assertNotIn("All set", rep.text())
        self.assertNotIn("voice.enabled", c)

    @__import__("unittest").skipIf(__import__("os").name == "nt", "tests POSIX behaviour (permissions, bash, /proc) that does not exist on Windows")
    def test_everything_already_done_is_skipped(self):
        Path(self.home, ".config/autostart").mkdir(parents=True)
        Path(self.home, ".config/autostart", "pacman-jarvis.desktop").write_text("x", encoding="utf-8")
        s = FakeSys(have=EVERYTHING | {"ollama"}, py={"PIL", "vosk"}, models=["llama3.1:8b", "pacman"])
        with mock.patch("pacman_ai.paths.home", return_value=Path(self.home)):
            (Path(self.home) / "models" / "vosk-x").mkdir(parents=True)
            (Path(self.home) / "voices").mkdir()
            (Path(self.home) / "voices" / "v.onnx").write_text("x", encoding="utf-8")
            w, c = self.wiz(s)
            w.go()
        by = {st.name: st.status for st in w.r.steps}
        self.assertEqual(by["system tools"], "skipped")
        self.assertEqual(by["starts at login"], "skipped")
        self.assertEqual(s.live, [])
        self.assertTrue(w.r.ok)

    def test_voice_step_downloads_and_turns_voice_on(self):
        s = FakeSys(have=EVERYTHING, py={"PIL"})
        w, c = self.wiz(s)
        with mock.patch("pacman_ai.paths.home", return_value=Path(self.home)):
            w.s_voice()
        self.assertEqual(w.r.steps[0].status, "done")
        self.assertEqual(self.voices.calls, ["y"])                           # the pip question was answered for you
        self.assertTrue(c["voice.enabled"])
        v2, _ = self.wiz(s)
        v2._voice_setup = Voices(rc=1)
        with mock.patch("pacman_ai.paths.home", return_value=Path(self.home + "/other")):
            v2.s_voice()
        self.assertEqual(v2.r.steps[0].status, "failed")

    def test_ollama_install_pull_and_own_model(self):
        s = FakeSys(models=None)
        w, c = self.wiz(s)
        with mock.patch("time.sleep"):
            w.s_brain()
        self.assertEqual(s.live[0], ["sh", "-c", SA.OLLAMA_INSTALLER])
        self.assertIn(["ollama", "pull", "qwen2.5:14b"], s.live)             # 16 GB RAM -> the 14b recommendation
        self.assertEqual(c["brain.ollama_model"], "qwen2.5:14b")
        self.assertEqual(self.mym.calls, ["qwen2.5:14b"])
        self.assertEqual(w.r.steps[0].status, "done")

    def test_ollama_failures_are_reported_with_the_exact_command(self):
        w, _ = self.wiz(FakeSys(models=None, ollama_fails=True))
        w.s_brain()
        self.assertEqual(w.r.steps[0].status, "failed")
        self.assertIn("ollama.com/install.sh", w.r.steps[0].fix)
        w, _ = self.wiz(FakeSys(have={"ollama"}, models=[], pull_ok=False))
        w.s_brain()
        self.assertEqual(w.r.steps[0].status, "failed")
        self.assertIn("ollama pull", w.r.steps[0].fix)

    def test_existing_model_is_kept_and_vision_is_optional(self):
        s = FakeSys(have={"ollama"}, models=["llama3.1:8b"])
        w, c = self.wiz(s, vision=True)
        w.s_brain()
        self.assertNotIn(["ollama", "pull", "qwen2.5:14b"], s.live)
        self.assertIn(["ollama", "pull", "moondream"], s.live)
        self.assertEqual(c["brain.ollama_model"], "llama3.1:8b")

    def test_old_daemon_is_swapped_out(self):
        s = FakeSys(daemon="active")
        w, _ = self.wiz(s)
        w.s_daemon()
        self.assertEqual(self.svc.calls, ["uninstall"])
        w, _ = self.wiz(FakeSys(daemon="inactive"))
        w.s_daemon()
        self.assertEqual(self.svc.calls, [])

    def test_one_broken_step_does_not_stop_the_rest(self):
        s = FakeSys(have=EVERYTHING, py={"PIL"}, models=["m"])
        w, _ = self.wiz(s)
        w.s_voice = lambda: 1 / 0
        w.s_brain = lambda: None
        rep = w.go()
        names = [st.name for st in rep.steps]
        self.assertIn("voice", names)
        self.assertEqual(next(st for st in rep.steps if st.name == "voice").status, "failed")
        self.assertIn("file fingerprint", names)                             # later steps still ran

    def test_skip_flag(self):
        s = FakeSys()
        w, _ = self.wiz(s, skip={"tools", "voice", "brain", "daemon", "autostart", "integrity"})
        w.go()
        self.assertEqual(s.live, [])


class Keyring(unittest.TestCase):
    class Runner:
        def __init__(self, store=None, rc=0):
            self.store, self.rc, self.calls = store, rc, []

        def __call__(self, cmd, inp=None):
            self.calls.append((cmd, inp))
            if cmd[1] == "store":
                self.store = inp
                return self.rc, ""
            if cmd[1] == "lookup":
                return (0, self.store + "\n") if self.store else (1, "")
            if cmd[1] == "clear":
                self.store = None
                return 0, ""
            return 1, ""

    def test_store_fetch_clear(self):
        r = self.Runner()
        have = lambda n: "/usr/bin/secret-tool"          # noqa: E731
        self.assertIsNone(K.fetch(r, have))
        self.assertTrue(K.store("hunter22", r, have))
        stored = next(c for c in r.calls if c[0][1] == "store")
        self.assertEqual(stored[1], "hunter22")                             # the password goes on stdin, never on a command line
        self.assertNotIn("hunter22", " ".join(stored[0]))
        self.assertEqual(K.fetch(r, have), "hunter22")
        self.assertTrue(K.clear(r, have))
        self.assertIsNone(K.fetch(r, have))

    def test_without_the_tool_nothing_happens_and_nothing_raises(self):
        none = lambda n: None                            # noqa: E731
        self.assertIsNone(K.fetch(self.Runner("x"), none))
        self.assertFalse(K.store("x", self.Runner(), none))
        self.assertFalse(K.clear(self.Runner(), none))
        self.assertIsNone(K.fetch(lambda c, i=None: (127, ""), lambda n: "/x"))

    def test_remember_checks_the_password_really_opens_the_vault(self):
        from pacman_ai.ext.vault import VaultError

        class V:
            def __init__(self, ok):
                self.ok = ok

            def exists(self):
                return True

            def unlock(self, pw):
                if not self.ok:
                    raise VaultError("wrong password")
        r = self.Runner()
        with mock.patch.object(K, "available", return_value=True), mock.patch.object(K.shutil, "which", return_value="/x"):
            ok, msg = K.remember_interactive(r, ask=lambda p: "pw", vault_factory=lambda: V(False))
            self.assertFalse(ok)
            self.assertIsNone(r.store)                                       # a wrong password is never stored
            ok, msg = K.remember_interactive(r, ask=lambda p: "pw", vault_factory=lambda: V(True))
            self.assertTrue(ok)
            self.assertEqual(r.store, "pw")

    def test_make_app_uses_the_keyring_without_prompting(self):
        from pacman_ai import cli, paths
        seen = {}

        class FakeApp:
            def __init__(self, vault_password=None):
                seen["pw"] = vault_password
        (paths.file("vault.enc")).write_bytes(b"x")
        os.environ.pop("PACMAN_VAULT_PASSWORD", None)
        with mock.patch("pacman_ai.ext.keyring.fetch", return_value="from-keyring"), mock.patch("pacman_ai.app.PacMan", FakeApp):
            cli.make_app(prompt_vault=False)
        self.assertEqual(seen["pw"], "from-keyring")


class Fv:
    def __init__(self):
        self.said = []
        self.listening = True

    def speak(self, t, follow=True, **k):
        self.said.append(t)


class FakeVP:
    def __init__(self, fail=False):
        self.got, self.fail = None, fail

    def enroll(self, pcms):
        if self.fail:
            raise ValueError("not enough clear speech")
        self.got = pcms

        class R:
            used, warnings = len(pcms), []
        return R()


def good_pcm():
    try:
        import numpy as np
    except ImportError:
        return None
    from test_v70_voiceprint import A, voice
    return voice(120, A, seed=1)


@unittest.skipIf(good_pcm() is None, "numpy needed to make test voices")
class Enroll(PMCase):
    def test_walks_through_six_sentences_and_turns_on_soft_mode(self):
        v, pcm, cfg, vp = Fv(), good_pcm(), Cfg(), FakeVP()
        en = H.VoiceEnroller(v.speak, lambda: pcm, vp, cfg, audit=mock.Mock())
        out = en.run()
        self.assertIn("Done", out)
        self.assertEqual(len(vp.got), 6)
        self.assertEqual(cfg["voice.speaker_mode"], "soft")
        self.assertEqual(sum("Sentence" in s for s in v.said), 6)
        self.assertFalse(en.running)

    def test_keeps_an_existing_mode_and_retries_unclear_sentences(self):
        v, pcm, cfg, vp = Fv(), good_pcm(), Cfg({"voice.speaker_mode": "strict"}), FakeVP()
        calls = iter([b"", pcm] + [pcm] * 10)
        H.VoiceEnroller(v.speak, lambda: next(calls), vp, cfg).run()
        self.assertEqual(cfg["voice.speaker_mode"], "strict")
        self.assertTrue(any("didn't catch" in s for s in v.said))
        self.assertEqual(len(vp.got), 6)

    def test_gives_up_politely_when_it_hears_nothing(self):
        v, vp, cfg = Fv(), FakeVP(), Cfg()
        out = H.VoiceEnroller(v.speak, lambda: b"", vp, cfg).run()
        self.assertIn("only got 0", out)
        self.assertIsNone(vp.got)
        self.assertNotIn("voice.speaker_mode", cfg)                          # nothing is switched on after a failed attempt

    def test_tool_and_phrases(self):
        I = offline.intent
        for p in ("learn my voice", "enroll my voice", "remember my voice"):
            self.assertEqual(I(p)["tool"], "voice.enroll", p)
        app = self.make_app()
        self.assertIn("isn't listening", app.registry.get("voice.enroll").fn())
        from pacman_ai.security.voiceprint import GUEST_TOOLS
        self.assertNotIn("voice.enroll", GUEST_TOOLS)
        self.assertGreaterEqual(app.guardian.check(app.registry.get("voice.enroll"), {}, False).level, 2)

    def test_voice_borrows_the_microphone_stream(self):
        from pacman_ai.interface.voice import Voice
        v = Voice(Cfg({"voice.speech_peak": 1500}), lambda t: None)
        import struct
        import threading
        loud = struct.pack("<" + "h" * 1600, *([6000] * 1600))
        quiet = struct.pack("<" + "h" * 1600, *([0] * 1600))

        def feeder():
            while v._tap is None:
                time.sleep(0.01)
            for _ in range(5):
                v._tap(loud)
            for _ in range(15):
                v._tap(quiet)
        threading.Thread(target=feeder, daemon=True).start()
        pcm = v.record_sentence(max_secs=10, silence_secs=0.5, wait_idle=0.1)
        self.assertGreater(len(pcm), 5 * 3200 - 1)
        self.assertIsNone(v._tap)                                            # the stream is handed back


class Announce(PMCase):
    def build(self, **cfg):
        self.bus = self.make_app().bus
        self.v, self.t = Fv(), [time.mktime((2026, 12, 10, 14, 0, 0, 0, 0, -1))]
        a = H.Announcer(Cfg(cfg), lambda: self.v, self.bus, now=lambda: self.t[0], gap=8.0)
        a.active = True
        return a

    def test_quiet_hours_parsing(self):
        q = H.in_quiet_hours
        mk = lambda h, m=0: time.struct_time((2026, 12, 10, h, m, 0, 0, 0, -1))   # noqa: E731
        self.assertTrue(q("23:00-07:00", mk(23, 30)))
        self.assertTrue(q("23:00-07:00", mk(3)))
        self.assertFalse(q("23:00-07:00", mk(7)))
        self.assertFalse(q("23:00-07:00", mk(14)))
        self.assertTrue(q("09:00-17:00", mk(12)))
        self.assertFalse(q("", mk(3)))
        self.assertFalse(q("junk", mk(3)))

    def test_announces_finished_jobs_and_serious_alerts_only(self):
        self.build()
        self.bus.publish("background_done", id=1, status="done", prompt="summarise the report", result="x")
        self.assertIn("summarise the report", self.v.said[-1])
        self.assertIn("done", self.v.said[-1])
        self.t[0] += 10
        self.bus.publish("alert", id=1, sev="medium", source="system", message="disk full")
        self.assertEqual(len(self.v.said), 1)                                # medium alerts stay silent
        self.bus.publish("alert", id=2, sev="high", source="files", message="a file changed")
        self.assertIn("Security alert", self.v.said[-1])

    def test_quiet_hours_silence_all_but_critical_and_gaps_apply(self):
        self.build()
        self.t[0] = time.mktime((2026, 12, 10, 2, 0, 0, 0, 0, -1))
        self.bus.publish("background_done", id=1, status="done", prompt="x", result="")
        self.bus.publish("alert", id=2, sev="high", source="f", message="m")
        self.assertEqual(self.v.said, [])
        self.bus.publish("alert", id=3, sev="critical", source="f", message="ransomware-like activity")
        self.assertEqual(len(self.v.said), 1)
        self.t[0] = time.mktime((2026, 12, 10, 14, 0, 0, 0, 0, -1))
        self.bus.publish("mission_done", id=1, status="done", goal="g")
        self.bus.publish("mission_done", id=2, status="done", goal="g2")        # inside the 8 s gap
        self.assertEqual(len(self.v.said), 2)

    def test_off_when_inactive_muted_or_configured_off(self):
        a = self.build()
        a.active = False
        self.bus.publish("background_done", id=1, status="done", prompt="x", result="")
        self.assertEqual(self.v.said, [])
        a.active = True
        self.v.listening = False
        self.bus.publish("background_done", id=2, status="done", prompt="x", result="")
        self.assertEqual(self.v.said, [])
        self.build(**{"voice.announce": False})
        self.bus.publish("background_done", id=3, status="done", prompt="x", result="")
        self.assertEqual(self.v.said, [])

    def test_secrets_are_not_spoken(self):
        self.build()
        self.bus.publish("background_done", id=1, status="done", prompt="use key sk-ant-api03-" + "A" * 40, result="")
        self.assertNotIn("sk-ant", self.v.said[-1])


class Alive(PMCase):
    def test_watchdog_restarts_a_dead_mic_loop_but_not_forever(self):
        app = self.make_app()

        class Th:
            def __init__(self, alive):
                self.alive = alive

            def is_alive(self):
                return self.alive
        app.voice = mock.Mock()
        app.voice._thread = Th(True)
        starts = []
        app.start_voice = lambda: (starts.append(1), "voice on")[1]
        t = [1000.0]
        w = J.Watchdog(app, max_per_hour=2, now=lambda: t[0])
        self.assertEqual(w.tick(), "off")
        w.expect()
        self.assertEqual(w.tick(), "ok")
        app.voice._thread = Th(False)
        self.assertEqual(w.tick(), "restarted")
        self.assertEqual(w.tick(), "restarted")
        self.assertEqual(w.tick(), "giving up")
        self.assertIn("Microphone", app.face.notice)
        self.assertEqual(len(starts), 2)
        t[0] += 3700
        self.assertEqual(w.tick(), "restarted")                              # the hourly budget refreshes
        self.assertEqual(app.face.notice, "")

    def test_watchdog_reports_an_unfixable_mic(self):
        app = self.make_app()
        app.voice = mock.Mock()
        app.voice._thread = None
        app.start_voice = lambda: "voice input unavailable: no recorder"
        w = J.Watchdog(app)
        w.expect()
        self.assertEqual(w.tick(), "giving up")
        self.assertIn("Microphone problem", app.face.notice)

    def test_briefing_once_per_day_in_waking_hours(self):
        app = self.make_app()
        said = []
        noon = lambda: time.mktime((2026, 12, 10, 9, 0, 0, 0, 0, -1))        # noqa: E731
        with mock.patch("pacman_ai.core.briefing.build", return_value=(["Good morning.", "It's Thursday.", "All systems nominal."], [])):
            self.assertTrue(J.todays_briefing(app, said.append, now=noon))
            self.assertFalse(J.todays_briefing(app, said.append, now=noon))     # already today
            self.assertEqual(said, ["Good morning. It's Thursday. All systems nominal."])
            app.cfg.set("jarvis.last_briefing", "")
            night = lambda: time.mktime((2026, 12, 10, 2, 0, 0, 0, 0, -1))      # noqa: E731
            self.assertFalse(J.todays_briefing(app, said.append, now=night))    # 2 am start: no briefing
            app.cfg.set("jarvis.briefing", False)
            self.assertFalse(J.todays_briefing(app, said.append, now=noon))
        app.cfg.set("jarvis.briefing", True)
        with mock.patch("pacman_ai.core.briefing.build", side_effect=RuntimeError("x")):
            self.assertFalse(J.todays_briefing(app, said.append, now=noon))     # a broken briefing never blocks startup

    def test_enrolment_is_offered_once(self):
        app = self.make_app()
        said = []
        self.assertTrue(J.first_run_offer(app, said.append))
        self.assertIn("learn my voice", said[0])
        self.assertFalse(J.first_run_offer(app, said.append))
        self.assertEqual(len(said), 1)

    def test_install_script_ships_extras_and_has_the_all_switch(self):
        txt = (Path(__file__).resolve().parent.parent / "install.sh").read_text(encoding="utf-8")
        self.assertIn("--all", txt)
        self.assertIn("setup-all --yes", txt)
        self.assertIn('cp -r "$HERE/extras"', txt)

    def test_cli_wires_up(self):
        from pacman_ai import cli
        p = cli.build_parser()
        a = p.parse_args(["setup-all", "--check", "--skip", "voice", "--keyring"])
        self.assertTrue(a.check and a.keyring)
        self.assertEqual(a.skip, ["voice"])
        self.assertTrue(p.parse_args(["vault-remember", "--forget"]).forget)


if __name__ == "__main__":
    unittest.main()
