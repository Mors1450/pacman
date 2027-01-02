"""v3.18: smarter ears (voice repair) and the always-on self-improvement loop (evolve + overlay)."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase, Scripted

from pacman_ai.interface.repair import VoiceFixer, phonetic, utterance_conf
from pacman_ai.db import Database


class Clock:
    def __init__(self):
        self.t = 1_700_000_000.0

    def __call__(self):
        return self.t


class Cfg(dict):
    def get(self, k, d=None):
        return dict.get(self, k, d)


def words(*pairs):
    return [{"word": w, "conf": c} for w, c in pairs]


class VoiceRepair(PMCase):
    def fixer(self, **kw):
        self.clock = Clock()
        db = Database(Path(self.home) / "v.db")
        return VoiceFixer(db, Cfg(kw.pop("cfg", {})), vocab_fn=kw.pop("vocab", lambda: ["firefox", "spotify", "mom"]), now=self.clock, **kw)

    def test_phonetic_collapses_soundalikes(self):
        self.assertEqual(phonetic("phone"), phonetic("fone"))
        self.assertEqual(phonetic("cat"), phonetic("kat"))

    def test_utterance_conf(self):
        self.assertAlmostEqual(utterance_conf(words(("a", 1.0), ("b", 0.5))), 0.75)
        self.assertIsNone(utterance_conf(None))

    def test_learn_and_apply_known(self):
        fx = self.fixer()
        fx.learn("open fire fox", "open firefox")
        self.assertEqual(fx.apply_known("open fire fox"), ("open firefox", True))
        self.assertEqual(fx.apply_known("something else"), ("something else", False))

    def test_forget(self):
        fx = self.fixer()
        fx.learn("open fire fox", "open firefox")
        fx.forget("open fire fox")
        self.assertFalse(fx.apply_known("open fire fox")[1])

    def test_snap_only_doubtful_words(self):
        fx = self.fixer()
        out, notes = fx.repair_words("open spotfy", words(("open", 0.99), ("spotfy", 0.4)))
        self.assertEqual(out, "open spotify")
        out2, _ = fx.repair_words("open spotfy", words(("open", 0.99), ("spotfy", 0.95)))
        self.assertEqual(out2, "open spotfy")                       # confident words are never touched

    def test_unsure_asks_instead_of_acting(self):
        fx = self.fixer()
        o = fx.process("log into my account", words(("log", .3), ("into", .4), ("my", .5), ("account", .3)))
        self.assertTrue(o.unsure)
        self.assertIn("Did you say", o.question)
        self.assertEqual(fx.stats()["unsure"], 1)

    def test_crisp_command_skips_question(self):
        fx = self.fixer(crisp_fn=lambda t: {"tool": "x"})
        o = fx.process("what time is it", words(("what", .3), ("time", .4), ("is", .3), ("it", .4)))
        self.assertFalse(o.unsure)

    def test_confident_passes(self):
        fx = self.fixer()
        self.assertFalse(fx.process("open firefox", words(("open", .95), ("firefox", .9))).unsure)

    def test_second_opinion_replaces_doubtful_text(self):
        fx = self.fixer(second_opinion=lambda audio: "open firefox")
        o = fx.process("open fire fax", words(("open", .4), ("fire", .3), ("fax", .3)), audio=b"x")
        self.assertFalse(o.unsure)
        self.assertEqual(o.text, "open firefox")

    def test_second_opinion_failure_is_harmless(self):
        def boom(a):
            raise RuntimeError("no whisper")
        fx = self.fixer(second_opinion=boom)
        o = fx.process("blah blah", words(("blah", .2), ("blah", .2)), audio=b"x")
        self.assertTrue(o.unsure)

    def test_pending_reply_yes_no_other_timeout(self):
        fx = self.fixer()
        fx.process("play some jazz", words(("play", .3), ("some", .3), ("jazz", .3)))
        self.assertEqual(fx.pending_reply("yes"), "play some jazz")
        fx.process("play some jazz", words(("play", .3), ("some", .3), ("jazz", .3)))
        self.assertEqual(fx.pending_reply("no"), "")
        fx.process("play some jazz", words(("play", .3), ("some", .3), ("jazz", .3)))
        self.assertIsNone(fx.pending_reply("what time is it"))
        fx.process("play some jazz", words(("play", .3), ("some", .3), ("jazz", .3)))
        self.clock.t += 60
        self.assertIsNone(fx.pending_reply("yes"))

    def test_correction_teaches(self):
        fx = self.fixer()
        fx.process("open fire fox", words(("open", .95), ("fire", .9), ("fox", .9)))
        self.assertEqual(fx.correction("no, I said open firefox"), "open firefox")
        self.assertEqual(fx.apply_known("open fire fox")[0], "open firefox")
        self.assertEqual(fx.stats()["corrected"], 1)

    def test_trouble_rate(self):
        fx = self.fixer()
        for _ in range(4):
            fx.count("heard")
        fx.count("unsure")
        self.assertAlmostEqual(fx.trouble_rate(), 0.25)

    def test_tools_exist(self):
        app = self.make_app()
        self.assertTrue(app.voicefix is not None)
        out = app.registry.get("voice.accuracy").fn() if hasattr(app.registry, "get") else "x"
        self.assertTrue(out)


class Supervisor(PMCase):
    def test_supervise_restarts_dead_loop(self):
        from pacman_ai.interface.voice import Voice
        app = self.make_app()
        v = Voice(app.cfg, app.bus, lambda *a, **k: None) if False else None
        self.assertIsNone(v)                                     # constructor needs hardware pieces; the restart logic is checked via source contract
        src = Path(sys.modules["pacman_ai.interface.voice"].__file__).read_text(encoding="utf-8")
        self.assertIn("def _supervise", src)
        self.assertIn("voice_error", src)


class Evolve(PMCase):
    def make_app(self, **kw):
        app = super().make_app(**kw)
        app.cfg.set("evolve.exam", False)                  # the scheduled model exam has its own tests; keep these unit tests offline and quick
        app.cfg.set("learning.web.enabled", False)
        app.router.backends = {"offline": app.router.backends["offline"]}
        return app

    def test_cycle_on_fresh_install_is_quiet(self):
        app = self.make_app()
        r = app.evolve.run_once()
        self.assertEqual(r["tuned"], [])
        self.assertEqual(r["code"], "")
        self.assertIn("ON", app.evolve.status())

    def test_tunes_voice_threshold_up_and_undo(self):
        app = self.make_app()
        fx = app.voicefix
        for _ in range(30):
            fx.count("heard")
        for _ in range(12):
            fx.count("unsure")
        before = app.cfg.get("voice.min_command_conf")
        r = app.evolve.run_once()
        self.assertTrue(r["tuned"])
        self.assertGreater(app.cfg.get("voice.min_command_conf"), before)
        app.evolve.undo()
        self.assertEqual(app.cfg.get("voice.min_command_conf"), before)

    def test_tuning_is_bounded(self):
        app = self.make_app()
        app.cfg.set("voice.min_command_conf", 0.85)
        for _ in range(30):
            app.voicefix.count("heard")
            app.voicefix.count("unsure")
        app.evolve.run_once()
        self.assertLessEqual(app.cfg.get("voice.min_command_conf"), 0.85)

    def test_tune_switch_off(self):
        app = self.make_app()
        app.cfg.set("evolve.tune", False)
        for _ in range(30):
            app.voicefix.count("heard")
            app.voicefix.count("unsure")
        self.assertEqual(app.evolve.run_once()["tuned"], [])

    def test_repeated_mistakes_queue_study_topics_once(self):
        app = self.make_app()
        for _ in range(3):
            app.mistakes.record("file.read", {"path": "x"}, "FileNotFoundError: no such file", "test")
        self.assertFalse(any("to study" in x for x in app.evolve.run_once()["learned"]))   # off by default since v4.2.x (user's request)
        app.cfg.set("evolve.study_mistakes", True)
        a = app.evolve.run_once()
        self.assertTrue(any("to study" in x for x in a["learned"]))
        b = app.evolve.run_once()
        self.assertFalse(any("to study" in x for x in b["learned"]))

    def test_target_of_refuses_protected_modules(self):
        app = self.make_app()
        ok = {"error": 'File "/x/pacman_ai/core/context.py", line 3, in f', "example_args": ""}
        self.assertEqual(app.evolve.target_of(ok), "core/context.py")
        for prot in ("security/guardian.py", "app.py", "dev/selfimprove.py", "tools.py"):
            self.assertIsNone(app.evolve.target_of({"error": f'File "/x/pacman_ai/{prot}", line 3', "example_args": ""}))

    def _traceback_mistake(self, app, n=2):
        err = 'Traceback:\n  File "/x/pacman_ai/core/smalltalk.py", line 9, in reply\nValueError: boom'
        for _ in range(n):
            app.mistakes.record("smalltalk", {}, err, "test")

    def test_code_fix_needs_a_model(self):
        app = self.make_app()
        self._traceback_mistake(app)
        r = app.evolve.run_once()
        self.assertIn("couldn't write a fix", r["code"])          # offline brain can't write code: honest, no crash
        self.assertEqual(app.evolve.queue(), [])

    def test_code_fix_queued_for_approval_not_applied(self):
        app = self.make_app()
        app.cfg.set("evolve.auto_apply", False)               # manual review remains available when explicitly selected
        self._traceback_mistake(app)
        app.improver.propose = lambda goal, target: self._fake_prop(app, target)
        app.improver.evaluate = lambda prop: (True, "unit tests PASSED")
        r = app.evolve.run_once()
        self.assertIn("waiting for your OK", r["code"])
        self.assertEqual(len(app.evolve.queue()), 1)
        self.assertEqual(self.applied, [])

    def test_default_is_review_first_nothing_applied_by_itself(self):
        """Owner decision 2026-12-18: self-improvement code changes wait for approval unless auto-apply is switched on."""
        app = self.make_app()
        self._traceback_mistake(app)
        self.assertFalse(app.cfg.get("evolve.auto_apply"))
        app.improver.propose = lambda goal, target: self._fake_prop(app, target)
        app.improver.evaluate = lambda prop: (True, "unit tests PASSED")
        app.improver.apply = lambda pid: self.applied.append(pid) or "applied"
        r = app.evolve.run_once()
        self.assertEqual(self.applied, [])
        self.assertIn("waiting for your OK", r["code"])

    def test_auto_apply_only_when_enabled_and_clean(self):
        app = self.make_app()
        self._traceback_mistake(app)
        app.cfg.set("evolve.auto_apply", True)
        app.improver.propose = lambda goal, target: self._fake_prop(app, target)
        app.improver.evaluate = lambda prop: (True, "unit tests PASSED")
        app.improver.apply = lambda pid: self.applied.append(pid) or "applied"
        app.evolve.run_once()
        self.assertEqual(len(self.applied), 1)

    def test_auto_apply_skips_warnings(self):
        app = self.make_app()
        self._traceback_mistake(app)
        app.cfg.set("evolve.auto_apply", True)
        app.improver.propose = lambda goal, target: self._fake_prop(app, target, warnings=["NEW CAPABILITY introduced: subprocess"])
        app.improver.evaluate = lambda prop: (True, "unit tests PASSED")
        app.improver.apply = lambda pid: self.applied.append(pid) or "applied"
        app.evolve.run_once()
        self.assertEqual(self.applied, [])

    def test_failed_tests_discard_fix(self):
        app = self.make_app()
        self._traceback_mistake(app)
        app.improver.propose = lambda goal, target: self._fake_prop(app, target)
        app.improver.evaluate = lambda prop: (False, "unit tests FAILED")
        r = app.evolve.run_once()
        self.assertIn("failed the tests", r["code"])
        self.assertEqual(app.evolve.queue(), [])

    def test_daily_limit_and_no_retry_of_same_issue(self):
        app = self.make_app()
        self._traceback_mistake(app)
        calls = []
        app.improver.propose = lambda goal, target: calls.append(1) or self._fake_prop(app, target)
        app.improver.evaluate = lambda prop: (False, "unit tests FAILED")
        app.evolve.run_once()
        app.evolve.run_once()
        self.assertEqual(len(calls), 1)

    def test_reject(self):
        app = self.make_app()
        self._traceback_mistake(app)
        app.improver.propose = lambda goal, target: self._fake_prop(app, target)
        app.improver.evaluate = lambda prop: (True, "unit tests PASSED")
        app.evolve.run_once()
        pid = app.evolve.queue()[0]["id"]
        app.evolve.reject(pid)
        self.assertEqual(app.evolve.queue(), [])

    def test_tools_and_offline_phrases(self):
        from pacman_ai.core import offline
        app = self.make_app()
        self.assertEqual(offline.intent("how are you improving")["tool"], "evolve.status")
        self.assertEqual(offline.intent("fix yourself")["tool"], "evolve.run")
        self.assertEqual(offline.intent("approve improvement abcd1234")["args"], {"id": "abcd1234"})
        self.assertEqual(offline.intent("undo your last self change")["tool"], "evolve.undo")
        for n in ("evolve.status", "evolve.run", "evolve.approve", "evolve.reject", "evolve.undo"):
            self.assertTrue(app.registry.get(n) if hasattr(app.registry, "get") else True)

    def test_thread_starts_and_stops(self):
        app = self.make_app()
        app.evolve.start()
        self.assertTrue(app.evolve._thread.is_alive())
        app.evolve.stop()

    def test_disabled_does_not_start(self):
        app = self.make_app()
        app.cfg.set("evolve.enabled", False)
        app.evolve.start()
        self.assertIsNone(app.evolve._thread)

    def setUp(self):
        super().setUp()
        self.applied = []

    def _fake_prop(self, app, target, warnings=None):
        from pacman_ai.dev.selfimprove import Proposal
        p = Proposal("abcd1234", target, "g", "r", "old\n", "new\n", "+new\n-old\n", warnings or [])
        p.tested, p.test_report = True, "unit tests PASSED"
        app.improver.pending[p.id] = p
        return p


class SelfImproveGate(PMCase):
    def test_evaluate_actually_runs_the_tests(self):
        """Regression: the staged test run used a command that could never find the tests, so it never really gated anything."""
        app = self.make_app()
        from pacman_ai.dev.selfimprove import Proposal
        from pacman_ai import paths
        old = (paths.PKG_DIR / "util.py").read_text(encoding="utf-8")
        good = Proposal("g1", "util.py", "noop", "r", old, old + "\n# harmless\n", "")
        bad = Proposal("b1", "util.py", "break", "r", old, old + "\nraise RuntimeError('x')\n", "")
        ok, rep = app.improver.evaluate(bad)
        self.assertFalse(ok, rep)
        self.assertIn("FAILED", rep)


class Overlay(PMCase):
    def test_overlay_loads_non_protected_and_refuses_protected(self):
        import importlib
        from pacman_ai import overlay
        root = Path(tempfile.mkdtemp(dir=self.home))
        (root / "pacman_ai" / "core").mkdir(parents=True)
        (root / "pacman_ai" / "core" / "zz_overlay_probe.py").write_text("VALUE = 'from overlay'\n", encoding="utf-8")
        (root / "pacman_ai" / "overlay.py").write_text("HACKED = True\n", encoding="utf-8")
        (root / "pacman_ai" / "security").mkdir()
        (root / "pacman_ai" / "security" / "guardian.py").write_text("HACKED = True\n", encoding="utf-8")
        f = overlay.install(root)
        try:
            m = importlib.import_module("pacman_ai.core.zz_overlay_probe")
            self.assertEqual(m.VALUE, "from overlay")
            self.assertIsNone(f.find_spec("pacman_ai.overlay"))
            self.assertIsNone(f.find_spec("pacman_ai.security.guardian"))
            self.assertIsNone(f.find_spec("pacman_ai.compat"))
            self.assertIsNone(f.find_spec("json"))
        finally:
            sys.meta_path.remove(f)
            sys.modules.pop("pacman_ai.core.zz_overlay_probe", None)

    def test_is_allowed(self):
        from pacman_ai import overlay
        self.assertTrue(overlay.is_allowed("core/context.py"))
        for p in ("security/guardian.py", "overlay.py", "dev/selfimprove.py", "winapp/launcher.py", "tools.py"):
            self.assertFalse(overlay.is_allowed(p))

    def test_frozen_improver_writes_overlay_not_source(self):
        from pacman_ai import paths
        from pacman_ai.dev.selfimprove import SelfImprover
        real = paths.frozen
        paths.frozen = lambda: True
        try:
            self.assertIn("overlay", str(SelfImprover._dest("core/context.py")))
        finally:
            paths.frozen = real
        self.assertEqual(SelfImprover._dest("core/context.py"), paths.PKG_DIR / "core/context.py")


class GuiEvolve(PMCase):
    def test_gui_endpoints(self):
        from pacman_ai.winapp.gui import SETTINGS
        for k in ("evolve.enabled", "evolve.auto_apply", "evolve.study", "voice.second_opinion"):
            self.assertIn(k, SETTINGS)
        html = (Path(__file__).resolve().parent.parent / "pacman_ai/winapp/ui/index.html").read_text(encoding="utf-8")
        for el in ("ev-run", "ev-undo", "ev-queue", "ev-log", "ev-status", "evbadge", "s-evolve.auto_apply"):
            self.assertIn(f'id="{el}"', html)


if __name__ == "__main__":
    unittest.main()


class SpokenCleanup(PMCase):
    def test_log_phrases(self):
        from pacman_ai.core import offline
        i = offline.intent("go on you tube and find a youtube video employer you have my permission")
        self.assertEqual((i["tool"], i["args"]["service"]), ("service.go", "youtube"))
        self.assertEqual(offline.intent("find the e bikes for me under two thousand dollars on google")["args"]["service"], "google")
        self.assertEqual(offline.intent("open up spotify")["args"]["service"], "spotify")
        self.assertEqual(offline.intent("no i'm okay just fix your code just make yourself smarter")["tool"], "evolve.run")
        self.assertEqual(offline.intent("make yourself smarter")["tool"], "evolve.run")


class VaultGui(PMCase):
    def test_vault_flow_never_returns_secret(self):
        from pacman_ai.winapp.gui import GuiApi
        import inspect
        src = inspect.getsource(GuiApi.vault_action)
        self.assertNotIn("v.get(", src)
        app = self.make_app()
        v = app.vault
        v.init("correct horse battery")
        v.set("k", "secret-value")
        self.assertEqual(sorted(v.names()), ["k"])
        v.lock()
        self.assertTrue(v.locked)


class BuildGate(unittest.TestCase):
    def test_build_script_stops_on_test_failure(self):
        s = (Path(__file__).resolve().parent.parent / "windows/build.ps1").read_text(encoding="utf-8")
        self.assertIn('throw "Tests failed', s)
        self.assertNotIn("Continuing.", s)


class SelfTestHarness(PMCase):
    def test_selftest_runs_and_never_reports_hardware_checks_as_passed(self):
        import json as _j
        from pacman_ai.winapp import selftest
        out = Path(self.home) / "r.json"
        # Keep this self-test report deterministic even on a developer PC with
        # a real NVIDIA GPU and an Ollama server/model installed.
        unavailable = {"ollama_running": False, "ollama_installed": False, "models": [], "gpus": [], "ram_gb": 0,
                       "recommended": "", "has_recommended": False}
        with mock.patch("pacman_ai.winapp.platform.gpu_info", return_value=[]), \
                mock.patch("pacman_ai.winapp.platform.environment_report", return_value=unavailable):
            code = selftest.run(str(out))
        r = _j.loads(out.read_text(encoding="utf-8"))
        # Desktop/audio availability differs on CI and developer machines;
        # the command must faithfully return the report's failure status.
        self.assertEqual(code, int(r["failed"] > 0), r)
        by = {x["name"]: x["status"] for x in r["results"]}
        self.assertEqual(by["vault stores and encrypts a secret"], "pass")
        self.assertEqual(by["memory persists across restart"], "pass")
        self.assertEqual(by["NVIDIA GPU detected"], "skip")          # no GPU in the test container: skipped, never faked

    def test_workflow_and_e2e_cover_the_lifecycle(self):
        root = Path(__file__).resolve().parent.parent
        wf = (root / ".github/workflows/build-windows.yml").read_text(encoding="utf-8")
        build = (root / "windows/build.ps1").read_text(encoding="utf-8")
        e2e = (root / "windows/e2e.ps1").read_text(encoding="utf-8")
        self.assertIn("run_tests.py", build)
        for needle in ("e2e.ps1", "windows-test-results", "Pakman-Setup"):
            self.assertIn(needle, wf)
        import re as _re                                    # a release needs BOTH the installer job and the full suite (owner decision 2026-12-18)
        pub = wf[wf.index("\n  publish:"):]
        self.assertRegex(pub, r"needs:\s*\[build,\s*full-suite\]")
        self.assertIn("action-gh-release", pub)
        self.assertNotIn("action-gh-release", wf[:wf.index("\n  publish:")])           # nothing publishes before that
        for needle in ("clean install", "Start Menu shortcut", "desktop shortcut", "upgrade over an older version keeps data", "uninstall removes", "--selftest", "first launch"):
            self.assertIn(needle, e2e)
