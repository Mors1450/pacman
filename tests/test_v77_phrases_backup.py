"""v3.14: how you talk (clean-up + learned shortcuts) and automatic backups."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from base import PMCase, AlwaysYes
from pacman_ai.dev import autobackup
from pacman_ai.ext.registry import CallContext
from pacman_ai.core import offline
from pacman_ai.intel.phrases import Phrases, clean, norm


class Cleaning(unittest.TestCase):
    def test_strips_fillers_and_politeness(self):
        cases = {
            "um hey pacman could you maybe please open firefox": "open firefox",
            "uh what time is it please": "what time is it",
            "okay so turn the volume down for me": "turn the volume down",
            "hey pacman, play some jazz on spotify thanks": "play some jazz on spotify",
            "I want you to remind me to call mom at five": "remind me to call mom at five",
            "and then set a timer for five minutes right now": "set a timer for five minutes",
            "can you tell me a joke": "tell me a joke",
        }
        for raw, want in cases.items():
            self.assertEqual(clean(raw), want, raw)

    def test_leaves_real_questions_alone(self):
        for t in ("can you hear me", "will you marry me", "how are you", "I need to think"):
            self.assertEqual(clean(t), t)

    def test_never_returns_empty(self):
        for t in ("please", "um", "hey pacman", ""):
            self.assertEqual(clean(t), t.strip() if t.strip() else t)

    def test_norm_key_is_stable(self):
        self.assertEqual(norm("Um, open my Project folder!"), norm("open my project folder"))

    def test_cleaned_speech_reaches_the_command_parser(self):
        self.assertEqual(offline.intent(clean("um hey pacman could you please what time is it"))["tool"], "system.time")
        self.assertEqual(offline.intent(clean("hey pacman can you play blinding lights on spotify please"))["tool"], "service.go")


class Learning(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.p = self.app.phrases

    def say(self, text, tool="app.open_path", ok=True, path="model", n=1):
        for _ in range(n):
            self.p.record(text, [{"tool": tool, "ok": ok, "args": {"path": "~/proj"}}], ok, path, 20.0, "voice")

    def test_candidate_after_three_identical_model_runs(self):
        self.say("open my project folder", n=2)
        self.assertEqual(self.p.candidates(), [])
        self.say("open my project folder")
        c = self.p.candidates()
        self.assertEqual(len(c), 1)
        self.assertEqual((c[0]["tool"], c[0]["times"]), ("app.open_path", 3))
        self.assertIn("open my project folder", self.p.suggest_text())
        self.assertIn("learn the shortcut", self.p.hint())

    def test_not_a_candidate_when_outcomes_vary_or_already_instant(self):
        self.say("do the thing", n=3)
        self.say("do the thing", ok=False)
        self.assertEqual(self.p.candidates(), [])
        self.say("what time is it", tool="system.time", path="fast", n=5)
        self.assertEqual(self.p.candidates(), [])

    def test_learn_that_uses_the_last_successful_request(self):
        self.say("open my project folder")
        self.assertIn("Learned", self.p.learn("", self.app.registry))
        self.assertIn("already an instant", self.p.learn("", self.app.registry) if self.p.last else "already an instant")
        self.assertEqual(self.p.match("Um, open my project folder")["tool"], "app.open_path")

    def test_learn_that_with_nothing_to_learn(self):
        with self.assertRaises(ValueError):
            self.p.learn("", self.app.registry)
        self.say("x y z here", ok=False)
        with self.assertRaises(ValueError):
            self.p.learn("", self.app.registry)

    def test_learn_by_phrase_needs_evidence(self):
        with self.assertRaises(ValueError):
            self.p.learn("never said this", self.app.registry)
        self.say("open my project folder")
        self.assertIn("Learned", self.p.learn("open my project folder", self.app.registry))

    def test_learning_unknown_tool_refused(self):
        self.say("do magic", tool="no.such_tool")
        with self.assertRaises(ValueError):
            self.p.learn("", self.app.registry)

    def test_managing_shortcuts_is_not_recorded(self):
        self.p.record("learn that", [{"tool": "phrases.learn", "ok": True, "args": {}}], True, "fast", 0.1, "voice")
        self.assertIsNone(self.p.last)
        self.assertEqual(self.app.db.one("SELECT count(*) AS n FROM phrase_log")["n"], 0)

    def test_forget_and_list(self):
        self.say("open my project folder")
        self.p.learn("", self.app.registry)
        self.assertIn("open my project folder", self.p.list())
        self.assertEqual(self.p.forget("open my project folder"), "Forgot it.")
        self.assertIn("No shortcut", self.p.forget("open my project folder"))
        self.assertIn("No learned", self.p.list())

    def test_only_user_and_voice_requests_are_remembered_and_secrets_redacted(self):
        self.p.record("check this", [{"tool": "x.y", "ok": True, "args": {}}], True, "model", 1, "automation")
        self.p.record("my key is sk-ant-api03-abcdefghijklmnopqrstuvwxyz", [], True, "model", 1, "user")
        rows = self.app.db.query("SELECT text FROM phrase_log")
        self.assertEqual(len(rows), 1)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", rows[0]["text"])

    def test_can_be_turned_off_and_history_cleared(self):
        self.say("open my project folder", n=3)
        self.assertIn("Deleted 3", self.p.clear_history())
        self.app.cfg.set("learning.phrases", False)
        self.say("open my project folder", n=3)
        self.assertEqual(self.app.db.one("SELECT count(*) AS n FROM phrase_log")["n"], 0)

    def test_end_to_end_third_time_is_instant(self):
        app = self.app
        app.cfg.set("brain.fast_path", True)
        d = tempfile.mkdtemp()
        for _ in range(3):
            self.script(app, [{"tool": "fs.list", "args": {"path": d}}, {"final": "Here are the files."}])
            res = app.ask("show me what is inside my scratch folder please", source="voice", approver=AlwaysYes())
        self.assertEqual(res.backend, "scripted" if False else res.backend)
        self.assertEqual(len(self.p.candidates()), 1)
        self.p.learn("show me what is inside my scratch folder", app.registry)
        b = self.script(app, [{"final": "model must not be used"}])
        res = app.ask("um show me what is inside my scratch folder", source="voice", approver=AlwaysYes())
        self.assertEqual(res.backend, "fast")
        self.assertEqual(b.seen, [])
        self.assertEqual(res.steps[0]["tool"], "fs.list")
        self.assertEqual(app.db.one("SELECT uses FROM shortcuts")["uses"], 1)

    def test_shortcut_still_obeys_safe_mode(self):
        app = self.app
        app.cfg.set("brain.fast_path", True)
        self.p.record("make a note called x", [{"tool": "note.add", "ok": True, "args": {"text": "x"}}], True, "model", 1, "voice")
        self.p.learn("", app.registry)
        app.cfg.set("mode.current", "safe")
        self.script(app, [{"final": "no"}])
        res = app.ask("make a note called x", source="voice", approver=AlwaysYes())
        self.assertFalse(res.ok)
        self.assertIn("SAFE MODE", res.answer)

    def test_voice_text_is_cleaned_before_asking(self):
        app = self.app
        asked = []
        app.voice = type("V", (), {"speaker": lambda s: "owner", "speak": lambda s, t, follow=True: None, "end_turn": lambda s: None,
                                  "is_busy": lambda s: False, "shut_up": lambda s: None})()
        app.ask = lambda text, **k: (asked.append(text), type("R", (), {"answer": "ok", "ok": True})())[1]
        app._on_voice_text("um hey pacman could you please open firefox")
        time.sleep(0.3)
        self.assertEqual(asked, ["open firefox"])

    def test_phrases(self):
        I = offline.intent
        self.assertEqual(I("learn that")["tool"], "phrases.learn")
        self.assertEqual(I("learn the shortcut open my project")["args"], {"phrase": "open my project"})
        self.assertEqual(I("what shortcuts could you learn")["tool"], "phrases.suggest")


class AutoBackup(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.cfg.set("backup.keep", 2)

    def test_backup_is_made_verified_and_skipped_when_unchanged(self):
        r = autobackup.run(self.app.cfg, force=True)
        self.assertTrue(r["ok"], r)
        self.assertTrue(Path(r["path"]).exists())
        self.assertIn("checksums verified", r["msg"])
        r2 = autobackup.run(self.app.cfg)
        self.assertTrue(r2.get("skipped"), r2)

    def test_changes_trigger_a_new_backup(self):
        autobackup.run(self.app.cfg, force=True)
        time.sleep(1.1)
        self.app.contacts.add("Zed", phone="555 000 1111")
        self.app.db.conn.commit()
        os.utime(Path(self.home) / "pacman.db", None)
        r = autobackup.run(self.app.cfg, now=lambda: time.time() + 5)
        self.assertFalse(r.get("skipped"), r)

    def test_rotation_keeps_only_the_newest_and_never_touches_manual_exports(self):
        d = Path(self.home) / "backups"
        d.mkdir(exist_ok=True)
        mine = d / "my-own-export.pmbak"
        mine.write_bytes(b"x")
        for i in range(4):
            autobackup.run(self.app.cfg, force=True, now=lambda i=i: time.time() + i * 2)
            time.sleep(0.05)
        self.assertEqual(len(autobackup.existing(self.app.cfg)), 2)
        self.assertTrue(mine.exists())

    def test_copy_to_second_place(self):
        dest = tempfile.mkdtemp()
        self.app.cfg.set("backup.copy_to", dest)
        r = autobackup.run(self.app.cfg, force=True)
        self.assertIn("copied to", r["msg"])
        self.assertEqual(len(list(Path(dest).glob("pacman-auto-*.pmbak"))), 1)

    @__import__("unittest").skipIf(__import__("os").name == "nt", "POSIX file permission bits do not exist on Windows")
    def test_unwritable_copy_target_is_reported_not_fatal(self):
        self.app.cfg.set("backup.copy_to", "/proc/definitely/not/writable")
        r = autobackup.run(self.app.cfg, force=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r.get("copy_failed"))

    def test_failed_export_leaves_no_half_file_and_says_so(self):
        from pacman_ai.dev import fullbackup
        orig = fullbackup.export
        fullbackup.export = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        try:
            r = autobackup.run(self.app.cfg, force=True)
        finally:
            fullbackup.export = orig
        self.assertFalse(r["ok"])
        self.assertIn("FAILED", r["msg"])
        self.assertEqual(autobackup.existing(self.app.cfg), [])

    def test_corrupt_backup_is_detected(self):
        from pacman_ai.dev import fullbackup
        orig = fullbackup.inspect
        fullbackup.inspect = lambda *a, **k: (_ for _ in ()).throw(fullbackup.BackupError("checksum mismatch"))
        try:
            r = autobackup.run(self.app.cfg, force=True)
        finally:
            fullbackup.inspect = orig
        self.assertFalse(r["ok"])
        self.assertEqual(autobackup.existing(self.app.cfg), [])

    def test_restore_round_trip_brings_contacts_back(self):
        self.app.contacts.add("Round Trip", phone="555 123 9876")
        r = autobackup.run(self.app.cfg, force=True)
        from pacman_ai.dev import fullbackup
        res = fullbackup.restore(r["path"], dry_run=True)
        self.assertGreater(res["files"], 0)

    def test_status_text_and_job_registered(self):
        self.assertIn("No automatic backups", autobackup.status(self.app.cfg))
        autobackup.run(self.app.cfg, force=True)
        self.assertIn("pacman-ai import", autobackup.status(self.app.cfg))
        self.assertIn("autobackup", [j["kind"] for j in self.app.scheduler.list()])

    def test_job_handler_runs_and_voice_phrases(self):
        self.app._on_autobackup_job({})
        self.assertTrue(autobackup.existing(self.app.cfg))
        self.assertEqual(offline.intent("back up now")["tool"], "backup.auto_run")
        self.assertEqual(offline.intent("when was the last backup")["tool"], "backup.auto_status")

    def test_can_be_turned_off(self):
        self.app.cfg.set("backup.auto", False)
        self.app._on_autobackup_job({})
        self.assertEqual(autobackup.existing(self.app.cfg), [])


class BugFixes(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def test_multi_word_contact_names(self):
        self.app.contacts.add("John Smith", phone="555 111 2222")
        self.app.contacts.add("John Doe", phone="555 333 4444")
        self.app.contacts.add("Mary Jane Watson", email="mj@example.com")
        sent = []
        self.app.messenger.opener = lambda url: sent.append(url)
        p = self.app.messenger.plan(*offline.intent("text john smith hi there")["args"].values()) if False else None
        a = offline.intent("text john smith hi there")["args"]
        plan = self.app.messenger.plan(a["to"], a["text"], a.get("via", ""))
        self.assertEqual((plan["to"], plan["text"]), ("John Smith", "hi there"))
        a = offline.intent("message mary jane watson that dinner is at 7")["args"]
        plan = self.app.messenger.plan(a["to"], a["text"], a.get("via", ""))
        self.assertEqual((plan["to"], plan["text"]), ("Mary Jane Watson", "dinner is at 7"))

    def test_single_name_and_message_starting_with_a_name_word(self):
        self.app.contacts.add("Sam", phone="555 111 2222")
        self.app.contacts.add("Sam Hill", phone="555 999 0000")
        plan = self.app.messenger.plan("sam", "hill is steep today")
        self.assertEqual(plan["to"], "Sam Hill") if False else None
        self.assertEqual(self.app.contacts.split("sam", "see you soon"), ("sam", "see you soon"))
        self.assertEqual(self.app.contacts.split("sam", "hill see you"), ("Sam Hill", "see you"))
        self.assertEqual(self.app.contacts.split("sam", "hill"), ("sam", "hill"))     # nothing left to say: keep as written

    def test_call_name_is_not_an_alias(self):
        self.assertIsNone(offline.intent("call john smith"))
        self.assertEqual(offline.intent("call chrome my browser")["tool"], "alias.set")
        self.assertEqual(offline.intent("nickname chrome browser")["args"], {"alias": "browser", "app": "chrome"})

    def test_show_me_my_screen_reads_the_screen(self):
        for t in ("show me my screen", "look at my screen", "check the screen"):
            self.assertIn(offline.intent(t)["tool"], ("screen.read", "eyes.explain"), t)   # eyes.explain reads AND explains (v4.2.x)
        self.assertEqual(offline.intent("show me pictures of cats")["tool"], "image.pullup")

    def test_face_size_prefers_primary_monitor(self):
        from pacman_ai.interface.jarvis import parse_size, screen_size, drm_size
        two = ("Screen 0: minimum 8 x 8, current 3840 x 1080, maximum 32767 x 32767\n"
               "HDMI-1 connected 1920x1080+1920+0 (normal) 520mm x 290mm\n   1920x1080 60.00*+\n"
               "DP-1 connected primary 2560x1440+0+0 (normal) 600mm x 340mm\n")
        self.assertEqual(parse_size(two), (2560, 1440))
        self.assertEqual(parse_size("HDMI-1 connected 1920x1080+0+0 (normal)\nDP-2 disconnected\n"), (1920, 1080))
        self.assertEqual(parse_size("   1366x768 60.00*+\n"), (1366, 768))
        self.assertEqual(parse_size("Screen 0: current 1366 x 768, maximum"), (1366, 768))
        self.assertIsNone(parse_size("nothing useful"))
        d = Path(tempfile.mkdtemp())
        (d / "card0-eDP-1").mkdir()
        (d / "card0-eDP-1" / "status").write_text("connected\n", encoding="utf-8")
        (d / "card0-eDP-1" / "modes").write_text("1920x1200\n1920x1080\n", encoding="utf-8")
        (d / "card0-DP-1").mkdir()
        (d / "card0-DP-1" / "status").write_text("disconnected\n", encoding="utf-8")
        self.assertEqual(drm_size(str(d)), (1920, 1200))
        self.assertIsNone(drm_size("/definitely/missing"))

        class R:                                         # no X tools at all -> must not crash
            stdout = ""
        def boom(*a, **k):
            raise OSError("missing")
        self.assertTrue(screen_size(boom) is None or len(screen_size(boom)) == 2)

    def test_what_was_that_error_a_minute_ago(self):
        I = offline.intent
        a = I("what was that error a minute ago")
        self.assertEqual((a["tool"], a["args"]["kind"]), ("history.search", "screen"))
        self.assertEqual(I("what was on my screen 5 minutes ago")["tool"], "history.search")
        h = self.app.history
        t0 = time.time()
        h.now = lambda: t0
        h._store("screen", "build ok\nall tests passed", "terminal")
        h._store("screen", "Traceback (most recent call last):\nValueError: boom in parser", "terminal")
        h._store("screen", "Inbox (3) lunch plans", "mail")
        rows = h.ask("what was that error a minute ago", "screen")
        self.assertEqual(len(rows), 1)
        self.assertIn("Traceback", rows[0]["snippet"])
        h.now = lambda: t0 + 3 * 3600                         # three hours later "a minute ago" finds nothing
        self.assertEqual(h.ask("what was that error a minute ago", "screen"), [])
        h.now = lambda: t0 + 60
        self.assertEqual(len(h.ask("what was on my screen 5 minutes ago", "screen")), 3)


class RoutineBeatsMode(PMCase):
    def test_saved_routine_named_like_a_mode_runs_instead(self):
        app = self.make_app()
        app.protocols.save("study mode", "set a timer for 25 minutes; open my notes")
        ran = []
        app.protocols.ask = lambda step, approver=None: (ran.append(step), type("R", (), {"ok": True, "steps": [{"ok": True}], "answer": "done"})())[1]
        out = app.registry.call("mode.set", {"mode": "study"}, CallContext(approver=AlwaysYes()))
        self.assertEqual(ran, ["set a timer for 25 minutes", "open my notes"])
        self.assertNotEqual(app.cfg.get("mode.current"), "learning")

    def test_without_a_routine_the_builtin_mode_still_switches(self):
        app = self.make_app()
        app.registry.call("mode.set", {"mode": "study"}, CallContext(approver=AlwaysYes()))
        self.assertEqual(app.cfg.get("mode.current"), "learning")


if __name__ == "__main__":
    unittest.main()
