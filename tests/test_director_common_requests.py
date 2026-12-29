"""Common multi-step requests are planned by the Director's parser with NO model call (owner priority 2026-12-21).
Each case was checked by hand; the earlier wrong plans are pinned as refusals or corrected plans:
- 'install discord and open it' used to open an app called "it";
- '...and tell me what's using the most memory' used to be dropped (only the first part was kept);
- 'find the file I downloaded yesterday' used to be a WEB search.
Real parser, registry and scopes; nothing runs (planning only)."""
import os
import time

from base import PMCase
from pacman_ai.core import director, offline

PLANS = {
    "check my battery and tell me the weather": [("intelligence_analyst", "battery.check"), ("research_agent", "weather.get")],
    "mute the volume and lock my pc": [("windows_operator", "system.volume"), ("windows_operator", "system.lock")],
    "take a screenshot and tell me what's on my screen": [("windows_operator", "screen.capture"), ("windows_operator", "eyes.explain")],
    "what's the time and what's the weather tomorrow": [("windows_operator", "system.time"), ("research_agent", "weather.get")],
    "install discord and open it": [("windows_operator", "apps.install"), ("windows_operator", "app.open")],
    "check my disk space and clean up my downloads folder": [("intelligence_analyst", "disk.usage"), ("windows_operator", "cleanup.run")],
    "check my pc health and tell me what's using the most memory": [("intelligence_analyst", "health.report"), ("intelligence_analyst", "system.processes")],
    "pause the music and tell me the time": [("windows_operator", "media.control"), ("windows_operator", "system.time")],
    "check for windows updates and tell me my storage": [("intelligence_analyst", "system.updates"), ("intelligence_analyst", "disk.usage")],
    "open steam and download cs2": [("windows_operator", "app.open"), ("windows_operator", "apps.install")],
    "what apps are running and close chrome": [("windows_operator", "app.running"), ("windows_operator", "app.close_all")],
    "remind me in 10 minutes to stretch and open spotify": [("windows_operator", "reminder.add"), ("windows_operator", "service.go")],
    "search the web for rtx 5090 reviews and summarise them": [("research_agent", "research.run")],
}


class CommonRequests(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def plan(self, q):
        return director.parser_plan(q, offline.intent, self.app.registry)

    def test_planned_by_the_parser_with_the_right_owners(self):
        for q, want in PLANS.items():
            steps = self.plan(q)
            self.assertIsNotNone(steps, q)
            self.assertEqual([(s["specialist"], s["tool"]) for s in steps], want, q)
            self.assertEqual([s["depends_on"] for s in steps], [[]] + [[i] for i in range(1, len(steps))], q)   # in order

    def test_it_takes_the_name_from_the_step_before(self):
        steps = self.plan("install discord and open it")
        self.assertEqual(steps[1]["args"], {"name": "discord"})

    def test_an_unclear_it_is_refused_not_guessed(self):
        self.assertIsNone(self.plan("find the file i downloaded yesterday and open it"))

    def test_no_part_is_dropped(self):
        steps = self.plan("check my pc health and tell me what's using the most memory")
        self.assertEqual(len(steps), 2)

    def test_downloaded_files_are_looked_for_on_the_pc_not_the_web(self):
        self.assertEqual(offline.intent("find the file i downloaded yesterday"), {"tool": "files.recent", "args": {"folder": "downloads", "days": 2}})
        self.assertEqual(offline.intent("find the pdf i downloaded")["args"]["kind"], "pdf")

    def test_files_recent_reads_the_real_folder(self):
        home = os.path.join(self.home, "fakehome")
        os.makedirs(os.path.join(home, "Downloads"))
        new = os.path.join(home, "Downloads", "invoice.pdf")
        old = os.path.join(home, "Downloads", "old.zip")
        open(new, "wb").write(b"x" * 2048)
        open(old, "wb").write(b"y")
        when = time.time() - 30 * 86400
        os.utime(old, (when, when))
        if os.name == "nt":                                   # Windows also keeps when the file ARRIVED (creation time): age that too
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateFileW.restype = wintypes.HANDLE
            h = k.CreateFileW(old, 0x100, 0, None, 3, 0x80, None)          # FILE_WRITE_ATTRIBUTES, OPEN_EXISTING
            ft = int((when + 11644473600) * 10_000_000)
            t = wintypes.FILETIME(ft & 0xFFFFFFFF, ft >> 32)
            self.assertTrue(k.SetFileTime(h, ctypes.byref(t), None, None))
            k.CloseHandle(h)
        from unittest import mock
        from pacman_ai import paths
        # Downloads comes from Windows itself (SHGetKnownFolderPath) - point the known-folder cache at the test folder
        with mock.patch("pathlib.Path.home", return_value=__import__("pathlib").Path(home)), \
                mock.patch.dict(paths._KNOWN_CACHE, {"downloads": os.path.join(home, "Downloads")}):
            open(os.path.join(home, "Downloads", "desktop.ini"), "w").write("[.ShellClassInfo]")   # Windows' hidden folder file
            out = self.app.registry.call("files.recent", {"days": 2}).output
            pdfs = self.app.registry.call("files.recent", {"days": 2, "kind": "pdf"}).output
        self.assertIn("invoice.pdf", out)
        self.assertNotIn("old.zip", out)
        self.assertNotIn("desktop.ini", out)                                    # CI-Windows run 50937324362 listed it as newest
        self.assertIn("invoice.pdf", pdfs)


class OpenThenWrite(PMCase):
    """'open notepad and write hello' was app.open_many('notepad, write hello'); 'then' was 'fixed' to 'the' by the typo fixer."""

    def test_open_then_type_short_text_into_that_window(self):
        app = self.make_app()
        plan = lambda q: director.parser_plan(q, offline.intent, app.registry)   # noqa: E731
        self.assertEqual([(s["tool"], s["args"]) for s in plan("open notepad and write hello")],
                         [("app.open", {"name": "notepad"}), ("app.type", {"text": "hello", "window": "notepad", "app": "notepad", "open": "false"})])
        self.assertEqual(plan("open notepad and write 'Dear Sam, see you at 5'")[1]["args"]["text"], "Dear Sam, see you at 5")
        self.assertIsNone(plan("open word and write an essay about dogs"))           # composing is the model's job
        self.assertIsNone(offline.intent("open notepad and write hello"))            # never two "apps"
        self.assertEqual(offline.intent("open chrome and spotify")["tool"], "app.open_many")

    def test_the_typo_fixer_leaves_real_words(self):
        self.assertEqual(offline.normalize("open word and then type my essay"), "open word and then type my essay")
        self.assertEqual(offline.normalize("opne notepad"), "open notepad")


class EveryToolHasAnOwner(PMCase):
    """Compound requests using these fell back to a model because the tool had no owning agent (measured: 287 of 405 parser
    tools had none). Sensitive tools stay with no agent at all."""

    def test_common_compound_requests_plan_without_a_model(self):
        app = self.make_app()
        for q, want in (("organize my downloads folder and then show me my largest files", ["files.organize", "storage.largest"]),
                        ("what's the weather and what's on my calendar tomorrow", ["weather.get", "calendar.upcoming"]),
                        ("mute and start a pomodoro", ["system.volume", "focus.start"]),
                        ("what did we talk about yesterday and what are my tasks", ["chat.recall", "goal.list"])):
            steps = director.parser_plan(q, offline.intent, app.registry)
            self.assertEqual([s["tool"] for s in steps or []], want, q)

    def test_sensitive_tools_belong_to_no_agent(self):
        from pacman_ai.core.specialists import GLOBAL_DENY
        for t in ("voice.listen", "memory.forget_last", "estop.trigger", "note.add", "message.send", "evolve.approve", "admin.service"):
            self.assertIsNone(director.role_for_tool(t), t)
        self.assertIn("voice.listen", GLOBAL_DENY)


class OpenWriteSave(PMCase):
    def test_open_write_and_save_in_that_window(self):
        app = self.make_app()
        steps = director.parser_plan("open notepad, write hi, and save it", offline.intent, app.registry)
        self.assertEqual([(s["tool"], s["args"]) for s in steps],
                         [("app.open", {"name": "notepad"}), ("app.type", {"text": "hi", "window": "notepad", "app": "notepad", "open": "false"}),
                          ("app.key", {"combo": "ctrl+s", "window": "notepad"})])   # a new file: Windows then shows Save As
        self.assertIsNone(offline.intent("open notepad, write hi, and save it"))        # never three "apps"
        self.assertEqual(offline.intent("copy that")["tool"], "clipboard.copy_last")
