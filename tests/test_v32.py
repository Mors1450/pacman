import hashlib, http.server, os, socket, threading, unittest, json
from pathlib import Path
from base import AlwaysYes, PMCase
from pacman_ai.computer import web
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import DenyApprover


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if self.path == "/big":
            self.send_response(200); self.send_header("Content-Length", str(5_000_000)); self.end_headers()
            try:
                self.wfile.write(b"x" * 5_000_000)
            except OSError:
                pass
        elif self.path == "/stream":                                  # no Content-Length: cap must still hold
            self.send_response(200); self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b"y" * 100_000)
            except OSError:
                pass
        elif self.path == "/evil":
            self.send_response(200); self.send_header("Content-Disposition", 'attachment; filename="../../etc/run me.sh"'); self.end_headers(); self.wfile.write(b"#!/bin/sh\necho hi\n")
        elif self.path == "/img":
            self.send_response(200); self.send_header("Content-Type", "image/png"); self.end_headers(); self.wfile.write(b"\x89PNG\r\n\x1a\n" + b"0" * 50)
        else:
            self.send_response(200); self.send_header("Content-Type", "text/plain"); self.end_headers(); self.wfile.write(b"hello world")


class Download(PMCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        try:
            with socket.create_connection(("127.0.0.1", cls.port), timeout=2):
                pass
        except PermissionError as e:
            cls.srv.shutdown()
            raise unittest.SkipTest(f"sandbox blocks loopback sockets: {e}") from e

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def u(self, p): return f"http://127.0.0.1:{self.port}{p}"

    # Pakman's own downloads carry the Windows Mark of the Web (Zone.Identifier, ZoneId 3), as a browser's do: a real NTFS stream
    # on Windows; elsewhere the function reports that it did nothing.
    def test_download_is_tagged_from_the_internet_without_the_query(self):
        if os.name != "nt":
            self.assertFalse(web.mark_of_the_web(os.path.join(self.home, "x"), "https://example.com/a"))
            self.skipTest("the Zone.Identifier stream exists only on Windows NTFS")
        from pacman_ai.winapp import filecheck
        a = web.download(self.u("/hello.txt?token=secret#frag"), os.path.join(self.home, "motw"), allow_private=True)
        with open(a["path"] + ":Zone.Identifier", encoding="utf-8") as f:
            raw = f.read()
        self.assertIn("ZoneId=3", raw)
        self.assertNotIn("secret", raw)
        self.assertEqual(filecheck.read_zone(a["path"])["zone"], 3)
        self.assertEqual(filecheck.read_zone(a["path"])["host"], "127.0.0.1")

    def test_download_basic_hash_noexec_and_no_overwrite(self):
        d = os.path.join(self.home, "dl")
        a = web.download(self.u("/hello.txt"), d, allow_private=True)
        self.assertEqual(Path(a["path"]).read_bytes(), b"hello world")
        self.assertEqual(a["sha256"], hashlib.sha256(b"hello world").hexdigest())
        self.assertFalse(os.stat(a["path"]).st_mode & 0o111)
        b = web.download(self.u("/hello.txt"), d, allow_private=True)
        self.assertNotEqual(a["path"], b["path"])
        self.assertEqual(sorted(os.listdir(d)), ["hello-1.txt", "hello.txt"])

    def test_size_caps_leave_no_partial_files(self):
        d = os.path.join(self.home, "dl")
        for path in ("/big", "/stream"):
            with self.assertRaises(web.WebError):
                web.download(self.u(path), d, max_bytes=1_000_000, allow_private=True)
        self.assertEqual([f for f in os.listdir(d)], [])

    def test_hostile_filename_is_neutralised(self):
        d = os.path.join(self.home, "dl")
        a = web.download(self.u("/evil"), d, allow_private=True)
        self.assertEqual(os.path.dirname(a["path"]), d)
        self.assertNotIn("..", os.path.basename(a["path"]))

    def test_private_hosts_blocked_by_default(self):
        with self.assertRaises(web.WebError):
            web.download(self.u("/x"), os.path.join(self.home, "dl"))
        with self.assertRaises(web.WebError):
            web.download("file:///etc/passwd", os.path.join(self.home, "dl"))

    def test_extension_from_content_type(self):
        a = web.download(self.u("/img"), os.path.join(self.home, "dl"), allow_private=True)
        self.assertTrue(a["path"].endswith(".png"))


class Tools(PMCase):
    def call(self, app, tool, args, ap=None):
        return app.registry.call(tool, args, CallContext(approver=ap or AlwaysYes()))

    def test_risk_levels(self):
        app = self.make_app()
        r = self.call(app, "file.download", {"url": "https://x.example/tool.sh"}, DenyApprover())
        self.assertTrue(r.denied)
        r = self.call(app, "file.download", {"url": "https://x.example/a.pdf"}, DenyApprover())
        self.assertTrue(r.denied)                                       # downloading always asks (risk >= 2 under balanced)

    def test_tool_download_records_and_flags_scripts(self):
        app = self.make_app()
        import pacman_ai.computer.web as w
        real = w.download
        def fake(url, dest, filename="", max_bytes=0, **k):
            p = os.path.join(dest, "setup.sh"); os.makedirs(dest, exist_ok=True); Path(p).write_text("echo", encoding="utf-8")
            return {"path": p, "size": 4, "sha256": "ab" * 32, "ctype": "text/x-sh", "url": url}
        w.download = fake
        self.addCleanup(setattr, w, "download", real)
        r = self.call(app, "file.download", {"url": "https://x.example/get", "folder": os.path.join(self.home, "dl")})
        self.assertTrue(r.ok, r.output)
        self.assertIn("NOT executable", r.output)
        self.assertTrue(os.path.exists(os.path.join(self.home, "dl", "setup.sh.download")))
        self.assertIn("setup.sh.download", self.call(app, "download.list", {}).output)

    def test_commons_parse_and_find(self):
        app = self.make_app()
        body = json.dumps({"query": {"pages": {"1": {"index": 1, "title": "File:Cat.jpg", "imageinfo": [{"thumburl": "https://upload.wikimedia.org/c.jpg", "descriptionurl": "https://commons.wikimedia.org/wiki/File:Cat.jpg",
                           "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}, "Artist": {"value": "<a href='x'>Jane</a>"}}}]}}}})
        import pacman_ai.computer.web as w
        real = w.fetch
        w.fetch = lambda url, timeout=15, allow_private=False: (url, 200, {}, body)
        self.addCleanup(setattr, w, "fetch", real)
        r = self.call(app, "image.find", {"query": "cat"})
        self.assertIn("CC BY-SA 4.0", r.output); self.assertIn("Jane", r.output); self.assertNotIn("<a", r.output)

    def test_image_pullup_urls(self):
        app = self.make_app()
        import pacman_ai.computer.browser as b
        opened = []
        real = b.open_url
        b.open_url = lambda u: opened.append(u) or "ok"
        self.addCleanup(setattr, b, "open_url", real)
        self.call(app, "image.pullup", {"query": "red panda", "engine": "ddg"})
        self.call(app, "image.pullup", {"query": "red panda"})
        self.assertIn("iax=images", opened[0]); self.assertIn("tbm=isch&q=red+panda", opened[1])

    def test_intents(self):
        from pacman_ai.core.offline import intent as i
        self.assertEqual(i("pull up pictures of red pandas")["tool"], "image.pullup")
        self.assertEqual(i("show me images of the moon")["args"]["query"], "the moon")
        self.assertEqual(i("download images of mountains")["args"], {"query": "mountains", "save": "true"})
        self.assertEqual(i("download https://example.com/a.pdf")["tool"], "file.download")
        self.assertEqual(i("pull up info on black holes")["tool"], "browser.pullup")


if __name__ == "__main__":
    unittest.main()

