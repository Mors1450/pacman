"""Blueprint 88/81: screenshots are masked before a CLOUD model sees them, and Pakman says what was shared. The desktop
(window list, identity, password boxes) and the cloud provider are labelled FAKES; Pillow, the router and audit are real."""
import os
import tempfile
import unittest

from base import PMCase
from pacman_ai.computer import screenshare as S


def png(path, w=400, h=300, color=(200, 200, 200)):
    from PIL import Image
    Image.new("RGB", (w, h), color).save(path)
    return path


WINDOWS = [(1, "Bank of Examples - Microsoft Edge", (100, 50, 120, 80), False), (2, "notes.txt - Notepad", (0, 0, 400, 300), True)]


def private(title, exe):
    return "Bank" in title


class Masking(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_private_windows_and_password_boxes_are_blacked_out(self):
        p = png(os.path.join(self.dir, "shot.png"))
        S.note_capture(p, windows=lambda: WINDOWS, identity=lambda h: {"exe": "msedge.exe"}, private_fn=private,
                       password_boxes=lambda: [(300, 200, 60, 20)], origin=(0, 0))
        out, note = S.prepare([p], "anthropic")
        from PIL import Image
        with Image.open(out[0]) as im:
            self.assertEqual(im.getpixel((150, 80)), (0, 0, 0))              # inside the bank window
            self.assertEqual(im.getpixel((320, 210)), (0, 0, 0))             # inside the password box
            self.assertEqual(im.getpixel((20, 20)), (200, 200, 200))         # the rest is untouched
        with Image.open(p) as im:
            self.assertEqual(im.getpixel((150, 80)), (200, 200, 200))        # the original is not changed
        self.assertIn("Shared with anthropic: a screenshot of your screen (in front: 'notes.txt - Notepad')", note)
        self.assertIn("private window (msedge)", note)
        self.assertIn("password box", note)

    def test_multi_monitor_origin_and_clean_shots(self):
        p = png(os.path.join(self.dir, "shot2.png"))
        S.note_capture(p, windows=lambda: [(1, "Bank", (-1820, 50, 120, 80), False)], identity=lambda h: {}, private_fn=private,
                       password_boxes=lambda: [], origin=(-1920, 0))
        self.assertEqual(S.lookup(p)["mask"][0][:2], (100, 50))              # left monitor at -1920 -> picture x 100
        q = png(os.path.join(self.dir, "shot3.png"))
        S.note_capture(q, windows=lambda: WINDOWS[1:], identity=lambda h: {}, private_fn=private, password_boxes=lambda: [], origin=(0, 0))
        out, note = S.prepare([q])
        self.assertEqual(out, [q])
        self.assertIn("nothing private was visible", note)

    def test_fail_closed_and_user_images(self):
        p = png(os.path.join(self.dir, "shot4.png"))
        S.note_capture(p, windows=lambda: WINDOWS, identity=lambda h: {}, private_fn=private,
                       password_boxes=lambda: (_ for _ in ()).throw(RuntimeError("UIA down")), origin=(0, 0))
        with self.assertRaises(RuntimeError):
            S.prepare([p])
        mine = png(os.path.join(self.dir, "holiday.png"))
        out, note = S.prepare([mine])
        self.assertEqual(out, [mine])
        self.assertIn("an image you gave me (holiday.png)", note)


class FakeCloud:
    """FAKE cloud backend: records the images it was given."""
    kind, native_tools, streams = "cloud", False, False

    def __init__(self):
        self.got = []

    def available(self):
        return True

    def complete(self, messages, system, max_tokens, temperature, images=None, json_mode=False, **kw):
        self.got.append(list(images or []))
        return "a notepad window"


class ThroughTheRouter(PMCase):
    def test_cloud_gets_the_masked_copy_local_gets_the_original_and_failures_dont_send(self):
        app = self.make_app()
        d = tempfile.mkdtemp()
        p = png(os.path.join(d, "shot.png"))
        S.note_capture(p, windows=lambda: WINDOWS, identity=lambda h: {}, private_fn=private, password_boxes=lambda: [], origin=(0, 0))
        cloud = FakeCloud()
        app.router.backends = {"anthropic": cloud, "offline": app.router.backends["offline"]}
        app.router.arms = lambda *a, **k: ["anthropic"]
        app.router.usage = None
        comp = app.router.complete([{"role": "user", "content": "what is on my screen?"}], "sys", hint="normal", images=[p])
        self.assertEqual(comp.backend, "anthropic")
        self.assertTrue(cloud.got[0][0].endswith(".shared.png"))
        self.assertIn("blacked out: private window", app.router.last_share)
        self.assertTrue(any(e.get("kind") == "cloud_image_share" for e in app.audit.tail(20)))
        self.assertTrue(app.bus.recent(10, kinds=("cloud_share",)))
        q = png(os.path.join(d, "shot5.png"))
        S.note_capture(q, windows=lambda: (_ for _ in ()).throw(RuntimeError("no desktop")), origin=(0, 0))
        comp = app.router.complete([{"role": "user", "content": "and now?"}], "sys", hint="normal", images=[q])
        self.assertEqual(comp.backend, "offline")                            # fail closed: the picture never left
        self.assertEqual(len(cloud.got), 1)
        self.assertIn("screenshot not sent", " ".join(app.router.last_errors))


if __name__ == "__main__":
    unittest.main()


class WindowOnly(unittest.TestCase):
    """Blueprint 81, region selection: share only the window in front, masked first, then cropped. Labelled FAKE desktop."""
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_crop_to_the_front_window_after_masking_and_fail_closed(self):
        from PIL import Image
        p = png(os.path.join(self.dir, "w.png"))
        wins = [(1, "Bank", (150, 100, 200, 150), False), (2, "notes.txt - Notepad", (100, 50, 200, 150), True)]
        S.note_capture(p, windows=lambda: wins, identity=lambda h: {}, private_fn=private, password_boxes=lambda: [], origin=(0, 0))
        out, note = S.prepare([p], "openai", "window")
        with Image.open(out[0]) as im:
            self.assertEqual(im.size, (200, 150))                           # just Notepad
            self.assertEqual(im.getpixel((10, 10)), (200, 200, 200))
            self.assertEqual(im.getpixel((120, 100)), (0, 0, 0))            # the bank window overlapping it stays black
        self.assertIn("only the window in front ('notes.txt - Notepad')", note)
        q = png(os.path.join(self.dir, "nofront.png"))
        S.note_capture(q, windows=lambda: [], identity=lambda h: {}, private_fn=private, password_boxes=lambda: [], origin=(0, 0))
        with self.assertRaises(RuntimeError):
            S.prepare([q], "openai", "window")
        self.assertEqual(S.prepare([q], "openai")[0], [q])                  # whole-screen mode still shares a clean shot
