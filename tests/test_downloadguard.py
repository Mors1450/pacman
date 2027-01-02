"""Each finished download gets the local safety check; you hear about it only when it needs a look (blueprint 365/408)."""
import os
import tempfile

from base import PMCase

from pacman_ai.security import downloadguard as G


class DownloadGuard(PMCase):
    def test_warns_only_for_risky_downloads_through_the_real_event_engine(self):
        app = self.make_app()
        sent = []
        app.notifier.send = lambda t, m, u="normal": sent.append((t, m))
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        bad, ok, pic = os.path.join(d, "invoice.docm"), os.path.join(d, "notes.txt"), os.path.join(d, "photo.jpg")
        import zipfile
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("word/vbaProject.bin", b"\x00")
            z.writestr("word/document.xml", "<w:document/>")
        open(ok, "w").write("hi")
        open(pic, "wb").write(b"\xff\xd8")
        self.assertIn("MACROS", G.verdict(bad))
        self.assertEqual(G.verdict(ok), "")                      # not a type that can run anything
        self.assertEqual(G.verdict(pic), "")
        app.events.start()
        self.addCleanup(app.events.stop)
        for p in (bad, ok):
            app.events.emit("download.finished", {"path": p, "size": os.path.getsize(p)}, key=f"dl:{p}", source="downloads")
        import time
        end = time.time() + 5
        while not sent and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.2)
        self.assertEqual(len(sent), 1, sent)
        self.assertIn("invoice.docm", sent[0][1])
        self.assertNotIn("SHA-256", sent[0][1])
        self.assertEqual(sum(1 for e in app.audit.tail(30) if e.get("kind") == "download_checked"), 1)   # .txt isn't checked at all

    def test_can_be_turned_off(self):
        app = self.make_app()
        app.cfg.set("security.check_downloads", False)
        self.assertIsNone(G.attach(app))
