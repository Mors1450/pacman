import os, time, zipfile, tempfile, unittest
from pathlib import Path
from base import AlwaysYes, PMCase
from pacman_ai import selftest
from pacman_ai.computer import cleanup, docwriter
from pacman_ai.ext.registry import CallContext


class SelfTest(PMCase):
    def test_runs_and_never_raises(self):
        app = self.make_app()
        res = selftest.run(app, say=lambda r: None, hardware=False)
        names = {r["name"] for r in res}
        self.assertIn("database", names)
        self.assertTrue(all(r["status"] in ("ok", "warn", "fail") for r in res))
        self.assertIn("working", selftest.render(res))

    def test_check_catches_exceptions(self):
        r = selftest.check("x", lambda: 1 / 0)
        self.assertEqual(r["status"], "fail")

    def test_crash_log_redacts(self):
        try:
            raise RuntimeError("boom sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV")
        except RuntimeError as e:
            import sys
            selftest.log_crash(*sys.exc_info())
        t = selftest.crash_log().read_text(encoding="utf-8")
        self.assertIn("boom", t)
        self.assertNotIn("ABCDEFGH", t)

    def test_bugreport(self):
        app = self.make_app()
        p = selftest.bugreport(app)
        self.assertIn("bug report", Path(p).read_text(encoding="utf-8"))


class Cleanup(PMCase):
    def test_preview_then_apply(self):
        from unittest import mock
        home = Path(tempfile.mkdtemp(dir=tempfile.gettempdir()))
        self.addCleanup(__import__("shutil").rmtree, home, True)
        tmp = home / "AppData/Local/Temp"                                         # stands in for %TEMP%
        (tmp / "x").mkdir(parents=True)
        old, new = tmp / "x/old.bin", tmp / "x/new.bin"
        old.write_bytes(b"a" * 1000); new.write_bytes(b"b" * 1000)
        t = time.time() - 30 * 86400
        os.utime(old, (t, t))
        (home / "proj/__pycache__").mkdir(parents=True)
        (home / "proj/__pycache__/a.pyc").write_bytes(b"1")
        with mock.patch.object(cleanup, "temp_dir", lambda: tmp):
            out = cleanup.run(["cache", "pycache"], False, home)
            self.assertIn("PREVIEW", out)
            self.assertTrue(old.exists())
            cleanup.run(["cache", "pycache"], True, home)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertFalse((home / "proj/__pycache__").exists())

    def test_downloads_go_to_the_recycle_bin(self):
        home = Path(tempfile.mkdtemp(dir=tempfile.gettempdir()))
        self.addCleanup(__import__("shutil").rmtree, home, True)
        (home / "Downloads").mkdir()
        f = home / "Downloads/old.iso"
        f.write_bytes(b"z")
        t = time.time() - 200 * 86400
        os.utime(f, (t, t))
        moved = []
        out = cleanup.run(["downloads"], True, home, recycle=lambda ps: moved.extend(ps) or "Moved 1 item(s) to the Recycle Bin")   # labelled fake
        self.assertEqual(moved, [str(f)])                                         # handed to the Recycle Bin mover, never unlinked here
        self.assertIn("Recycle Bin", out)

    def test_emptying_the_recycle_bin_is_flagged_permanent(self):
        from unittest import mock
        with mock.patch.object(cleanup, "recycle_bin_size", lambda: (5000, 3)):
            out = cleanup.run(["trash"], False)
            self.assertIn("PERMANENT", out)
            emptied = []
            cleanup.run(["trash"], True, empty_bin=lambda: emptied.append(1) or True)   # labelled fake
        self.assertEqual(emptied, [1])
        self.assertNotIn("trash", cleanup.run(None, False).split("Not included")[0])   # never part of the default

    def test_unknown_category(self):
        with self.assertRaises(ValueError):
            cleanup.run(["everything"])

    def test_tool_apply_requires_approval(self):
        app = self.make_app()
        from pacman_ai.security.approvals import DenyApprover
        r = app.registry.call("cleanup.run", {"categories": "pycache", "apply": "true"}, CallContext(approver=DenyApprover()))
        self.assertTrue(r.denied)
        r = app.registry.call("cleanup.run", {}, CallContext(approver=DenyApprover()))
        self.assertTrue(r.ok)


class DocWriter(PMCase):
    def test_docx_roundtrip(self):
        import xml.dom.minidom
        d = tempfile.mkdtemp(dir=tempfile.gettempdir()); self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "r.docx")
        docwriter.create(p, "# Head\n- item <one> & two\nplain **bold** text", "My Title")
        with zipfile.ZipFile(p) as z:
            self.assertIsNone(z.testzip())
            xml.dom.minidom.parseString(z.read("word/document.xml"))
            self.assertIn("&lt;one&gt;", z.read("word/document.xml").decode())
        app = self.make_app()
        r = app.registry.call("doc.read", {"path": p}, CallContext(approver=AlwaysYes()))
        self.assertIn("My Title", r.output)

    def test_tool_backs_up_and_html_escapes(self):
        d = tempfile.mkdtemp(dir=tempfile.gettempdir()); self.addCleanup(__import__("shutil").rmtree, d, True)
        app = self.make_app()
        p = os.path.join(d, "a.html")
        ctx = CallContext(approver=AlwaysYes())
        app.registry.call("doc.create", {"path": p, "content": "<script>x</script>"}, ctx)
        self.assertNotIn("<script>", Path(p).read_text(encoding="utf-8"))
        r = app.registry.call("doc.create", {"path": p, "content": "v2"}, ctx)
        self.assertTrue(r.ok, r.output)

    def test_bad_extension(self):
        with self.assertRaises(ValueError):
            docwriter.create("/tmp/x.exe", "a")

    def test_markdown_text_and_csv_are_written_exactly(self):
        """Blueprint 349: the plain formats, read back through the real doc.read tool."""
        d = tempfile.mkdtemp(dir=tempfile.gettempdir()); self.addCleanup(__import__("shutil").rmtree, d, True)
        app = self.make_app()
        ctx = CallContext(approver=AlwaysYes())
        for name, content, want in (("n.md", "- one\n- two", "# Notes\n\n- one\n- two"), ("n.txt", "plain é text", "plain é text"),
                                    ("t.csv", "a,b\n1,2\n", "a,b\n1,2\n")):
            p = os.path.join(d, name)
            docwriter.create(p, content, "Notes")
            self.assertEqual(Path(p).read_text(encoding="utf-8"), want, name)
            self.assertTrue(app.registry.call("doc.read", {"path": p}, ctx).ok, name)


class Offline(unittest.TestCase):
    def test_intents(self):
        from pacman_ai.core import offline
        for phrase, tool in (("clean my pc", "cleanup.run"), ("run a self-test", "selftest.run"), ("test everything", "selftest.run")):
            self.assertEqual(offline.intent(phrase)["tool"], tool, phrase)
        self.assertEqual(offline.intent("run the cleanup")["args"], {"apply": "true"})


class CrashLogKeepsHistory(PMCase):
    """A start-up crash used to OVERWRITE crash.log with an unredacted traceback; now every crash is added, redacted, and capped."""

    def test_startup_crash_is_added_and_redacted(self):
        from unittest import mock
        from pacman_ai.winapp import launcher
        self.make_app()
        p = selftest.crash_log()
        p.write_text("=== earlier crash ===\nolder details\n", encoding="utf-8")

        class Boom:
            def __init__(self, *a, **k):
                raise RuntimeError("start failed sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV")
        shown = []
        with mock.patch.object(launcher, "Runtime", Boom), \
                mock.patch.object(launcher, "_message_box", lambda t, x: shown.append(x)), \
                mock.patch.object(selftest, "install_crash_handlers", lambda: None):
            launcher.main([])
        t = p.read_text(encoding="utf-8")
        self.assertIn("older details", t)                      # the earlier crash is still there
        self.assertIn("start failed", t)
        self.assertIn("(start-up)", t)
        self.assertNotIn("ABCDEFGH", t)                         # the key never lands on disk
        self.assertTrue(shown and "ABCDEFGH" not in shown[0])

    def test_crash_log_is_capped(self):
        import sys
        self.make_app()
        p = selftest.crash_log()
        p.write_text("x" * (selftest.CRASH_LOG_MAX + 10), encoding="utf-8")
        try:
            raise ValueError("after the cap")
        except ValueError:
            selftest.log_crash(*sys.exc_info())
        self.assertIn("after the cap", p.read_text(encoding="utf-8"))
        self.assertLess(p.stat().st_size, 10_000)
        self.assertTrue(p.with_name("crash.log.1").exists())  # the old log is kept once, not deleted

    def test_backups_skip_both_crash_logs(self):
        from pacman_ai.dev import fullbackup
        self.assertTrue({"crash.log", "crash.log.1"} <= fullbackup.SKIP_NAMES)
