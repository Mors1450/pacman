"""'Put it on my screen' on REAL Windows (CI-Windows, desktop-acceptance): a real PNG is opened by Pakman's show_on_desktop and
a window showing it must appear (Windows' photo app, or Microsoft Edge when no photo app is registered - Windows Server
runners have none). Then the real web search: Bing Images -> compare -> save -> open on the screen. That part is skipped,
with the reason printed, if Bing refuses this runner - never silently passed."""
import os
import struct
import tempfile
import time
import unittest
import zlib
from pathlib import Path

WIN = os.name == "nt"


def real_png(path: Path, w=320, h=200):
    raw = b"".join(b"\x00" + b"".join(bytes((x * 255 // w, y * 255 // h, 128)) for x in range(w)) for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def close_windows_titled(fragment):
    import ctypes
    from pacman_ai.winapp import desktop_win
    for h, t in desktop_win._windows():
        if fragment.lower() in t.lower():
            ctypes.WinDLL("user32").PostMessageW(h, 0x0010, 0, 0)          # WM_CLOSE


@unittest.skipUnless(WIN, "Windows only")
class OnTheScreen(unittest.TestCase):
    def test_a_saved_photo_opens_in_a_real_window(self):
        from pacman_ai.intel import imagegen as G
        p = Path(tempfile.mkdtemp()) / f"img-pakman-test-{os.getpid()}.png"
        real_png(p)
        self.addCleanup(close_windows_titled, p.stem)
        out = G.show_on_desktop(p, wait=15)
        print("show_on_desktop:", out)
        self.assertIn("It's on your screen now", out)
        from pacman_ai.winapp import desktop_win
        self.assertTrue(any(p.stem.lower() in t.lower() for _h, t in desktop_win._windows()), "no window shows the photo")

    def test_real_web_photo_compared_saved_and_shown(self):
        import pacman_ai.paths as P
        os.environ["PACMAN_HOME"] = tempfile.mkdtemp()
        from pacman_ai.intel.imagegen import ImageMaker

        class Cfg(dict):
            def get(self, k, d=None):
                return dict.get(self, k, d)

        class Audit:
            def log(self, *a, **k):
                pass
        maker = ImageMaker(Cfg(), Audit())
        out = maker.find_photo("Lamborghini Aventador", desktop=True)
        print("find_photo:", out)
        if "couldn't load a photo here" in out:
            close_windows_titled("Bing")
            self.skipTest("Bing Images refused or returned nothing to this CI runner (opened results in the browser instead)")
        name = out.split("[[image:")[1].split("]]")[0]
        self.addCleanup(close_windows_titled, name.rsplit(".", 1)[0])
        self.assertTrue((P.sub("images") / name).stat().st_size > 2000)
        self.assertRegex(out, r"photo from [\w.-]+ \(https?://")
        self.assertIn("It's on your screen now", out)


if __name__ == "__main__":
    unittest.main()
