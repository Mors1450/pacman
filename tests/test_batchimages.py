"""Batch picture conversion (blueprint 362) on real image files: copies only, progress per file, stop between files."""
from pathlib import Path

from base import PMCase
from pacman_ai.computer import batchimages as B
from pacman_ai.core import offline


class Batch(PMCase):
    def make(self, n=3):
        from PIL import Image
        d = Path(self.home) / "pics"
        d.mkdir()
        for i in range(n):
            Image.new("RGBA", (2000, 1000), (i * 40, 10, 10, 255)).save(d / f"p{i}.png")
        (d / "notes.txt").write_text("not a picture", encoding="utf-8")
        return d

    def test_convert_shrink_progress_and_originals_untouched(self):
        from PIL import Image
        d = self.make()
        seen = []
        out = B.convert(d, "jpg", 800, progress=lambda i, n, name: seen.append((i, n)))
        self.assertIn("Converted 3 of 3 picture(s) to JPG, at most 800 px", out)
        self.assertEqual(seen, [(1, 3), (2, 3), (3, 3)])
        with Image.open(d / "converted-jpg" / "p0.jpg") as im:
            self.assertEqual(im.size, (800, 400))
        self.assertEqual(sorted(p.name for p in d.iterdir() if p.is_file()), ["notes.txt", "p0.png", "p1.png", "p2.png"])
        B.convert(d, "jpg")
        self.assertTrue((d / "converted-jpg" / "p0 (2).jpg").exists())             # never overwrites

    def test_stop_between_files(self):
        d = self.make()
        calls = iter(["", "Emergency Stop is on"])
        out = B.convert(d, "png", should_stop=lambda: next(calls, "stop"))
        self.assertIn("Stopped after 1 of 3 picture(s): Emergency Stop is on", out)

    def test_phrases(self):
        self.assertEqual(offline.intent("convert all the photos in downloads to jpg"), {"tool": "files.convert_images", "args": {"folder": "downloads", "to": "jpg"}})
        self.assertEqual(offline.intent("shrink the pictures in C:\\\\pics"), {"tool": "files.convert_images", "args": {"folder": "C:\\\\pics", "max_side": "1600"}})
