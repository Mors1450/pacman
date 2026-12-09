import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.ext import keyring as K
from pacman_ai.interface import handsfree as H


class Cfg(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v


class FakeDpapi:
    """Labelled mock of Windows DPAPI for portable unit tests; the real round-trip is RealDpapi below (runs on Windows only)."""
    def protect(self, b):
        return b"DPAPI:" + bytes(reversed(b))

    def unprotect(self, b):
        if not b.startswith(b"DPAPI:"):
            raise OSError(13, "not ours")
        return bytes(reversed(b[6:]))


class Keyring(PMCase):
    def test_store_fetch_clear_and_the_file_is_not_plain_text(self):
        api = FakeDpapi()
        self.assertIsNone(K.fetch(api))
        self.assertTrue(K.store("hunter22", api))
        self.assertNotIn(b"hunter22", (Path(os.environ["PACMAN_HOME"]) / K.FILE).read_bytes())
        self.assertEqual(K.fetch(api), "hunter22")
        self.assertTrue(K.remembered())
        self.assertTrue(K.clear())
        self.assertIsNone(K.fetch(api))
        self.assertFalse(K.clear())

    def test_without_dpapi_or_with_a_foreign_file_nothing_raises(self):
        if not K.available():                                                # not Windows: nothing to protect with, so nothing is written
            self.assertFalse(K.store("x"))
            self.assertIsNone(K.fetch())
        (Path(os.environ["PACMAN_HOME"]) / K.FILE).write_bytes(b"garbage")
        self.assertIsNone(K.fetch(FakeDpapi()))                              # another user's / corrupted file: just locked, no crash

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
        api = FakeDpapi()
        ok, _ = K.remember_interactive(api, ask=lambda p: "pw", vault_factory=lambda: V(False))
        self.assertFalse(ok)
        self.assertFalse(K.remembered())                                     # a wrong password is never stored
        ok, _ = K.remember_interactive(api, ask=lambda p: "pw", vault_factory=lambda: V(True))
        self.assertTrue(ok)
        self.assertEqual(K.fetch(api), "pw")

    def test_make_app_unlocks_with_the_remembered_password_and_drops_a_stale_one(self):
        from pacman_ai import cli
        from pacman_ai.ext.vault import Vault
        os.environ.pop("PACMAN_VAULT_PASSWORD", None)
        Vault().init("correct horse battery")
        seen = []

        class FakeApp:
            def __init__(self, vault_password=None):
                seen.append(vault_password)
        api = FakeDpapi()
        with mock.patch.object(K, "_api", lambda a=None: api), mock.patch("pacman_ai.app.PacMan", FakeApp):
            K.store("correct horse battery", api)
            cli.make_app(prompt_vault=False)
            K.store("an old password", api)                                  # the vault password was changed since
            cli.make_app(prompt_vault=False)
        self.assertEqual(seen, ["correct horse battery", None])            # stale one: start locked instead of crashing
        self.assertFalse(K.remembered())                                     # ...and forget it


@unittest.skipUnless(os.name == "nt", "real Windows DPAPI round-trip (Unit-Windows evidence)")
class RealDpapi(PMCase):
    def test_round_trip_with_the_real_windows_api(self):
        self.assertTrue(K.available())
        self.assertTrue(K.store("p\u00e4ssw\u00f6rd 123"))
        blob = (Path(os.environ["PACMAN_HOME"]) / K.FILE).read_bytes()
        self.assertNotIn("p\u00e4ssw\u00f6rd".encode("utf-8"), blob)
        self.assertEqual(K.fetch(), "p\u00e4ssw\u00f6rd 123")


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
    def test_cli_wires_up(self):
        from pacman_ai import cli
        p = cli.build_parser()
        self.assertTrue(p.parse_args(["vault-remember", "--forget"]).forget)


if __name__ == "__main__":
    unittest.main()
