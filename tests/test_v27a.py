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
        home = Path(tempfile.mkdtemp(dir=tempfile.gettempdir()))
        self.addCleanup(__import__("shutil").rmtree, home, True)
        (home / ".cache/x").mkdir(parents=True)
        old, new = home / ".cache/x/old.bin", home / ".cache/x/new.bin"
        old.write_bytes(b"a" * 1000); new.write_bytes(b"b" * 1000)
        t = time.time() - 30 * 86400
        os.utime(old, (t, t))
        (home / "proj/__pycache__").mkdir(parents=True)
        (home / "proj/__pycache__/a.pyc").write_bytes(b"1")
        out = cleanup.run(["cache", "pycache"], False, home)
        self.assertIn("PREVIEW", out)
        self.assertTrue(old.exists())
        cleanup.run(["cache", "pycache"], True, home)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertFalse((home / "proj/__pycache__").exists())

    def test_downloads_moved_not_deleted(self):
        home = Path(tempfile.mkdtemp(dir=tempfile.gettempdir()))
        self.addCleanup(__import__("shutil").rmtree, home, True)
        (home / "Downloads").mkdir()
        f = home / "Downloads/old.iso"
        f.write_bytes(b"z")
        t = time.time() - 200 * 86400
        os.utime(f, (t, t))
        out = cleanup.run(["downloads"], True, home)
        self.assertFalse(f.exists())
        self.assertIn("recoverable", out)
        self.assertTrue(list((Path(os.environ["PACMAN_HOME"]) / "trash").glob("cleanup-*/old.iso")))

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


class Offline(unittest.TestCase):
    def test_intents(self):
        from pacman_ai.core import offline
        for phrase, tool in (("clean my pc", "cleanup.run"), ("run a self-test", "selftest.run"), ("test everything", "selftest.run")):
            self.assertEqual(offline.intent(phrase)["tool"], tool, phrase)
        self.assertEqual(offline.intent("run the cleanup")["args"], {"apply": "true"})
