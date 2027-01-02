"""The real mouse wheel and a real drag (computer/mouse.py SendInput, through the mouse.scroll / mouse.drag tools - no fake
user32) against a local page in a real Edge window. The page reports what it received in its own title: how far it
scrolled, and where the dragged box ended up. CI-Windows evidence; skipped elsewhere."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from base import PMCase

PAGE = """<!doctype html><title>PM drag probe</title>
<style>body{margin:0;height:6000px;font:16px sans-serif}#box{position:absolute;left:80px;top:120px;width:140px;height:90px;
background:#3a7;color:#fff}</style>
<div id=box role=button aria-label="Pakman drag box">drag me</div>
<script>
let down=null, moved=0;
const show=()=>{document.title='PM y='+Math.round(scrollY)+' dx='+moved};
addEventListener('scroll',show);
box.addEventListener('mousedown',e=>{down=[e.clientX,parseInt(box.style.left||80)];e.preventDefault()});
addEventListener('mousemove',e=>{if(down){box.style.left=(down[1]+e.clientX-down[0])+'px'}});
addEventListener('mouseup',e=>{if(down){moved=Math.round(e.clientX-down[0]);down=null;show()}});
show();
</script>"""


def _edge():
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        p = Path(base or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if base and p.is_file():
            return str(p)
    return shutil.which("msedge.exe") or ""


def wait_for(fn, seconds=15.0, step=0.25):
    end = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(step)


@unittest.skipUnless(os.name == "nt" and _edge(), "a real Edge window on Windows")
class RealDragAndScroll(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win as d
        self.d = d
        self.prof = tempfile.mkdtemp(prefix="pm-edge-mouse-")
        page = Path(self.prof) / "probe.html"
        page.write_text(PAGE, encoding="utf-8")
        self.p = subprocess.Popen([_edge(), f"--user-data-dir={self.prof}", "--no-first-run", "--no-default-browser-check",
                                   "--new-window", "--window-position=0,0", "--window-size=1100,800", page.as_uri()])
        self.hwnd = wait_for(lambda: next((h for h, t in d._windows() if t.startswith("PM y=")), 0), 60)
        self.assertTrue(self.hwnd, "the Edge window never appeared")
        d.focus_hwnd(self.hwnd)
        time.sleep(1.5)
        self.app = self.make_app()

    def tearDown(self):
        subprocess.run(["taskkill", "/PID", str(self.p.pid), "/T", "/F"], capture_output=True)
        time.sleep(1)
        shutil.rmtree(self.prof, True)
        super().tearDown()

    def title(self):
        return next((t for h, t in self.d._windows() if h == self.hwnd), "")

    def state(self):
        """(scrollY, dx) from the page's own title; Edge adds ' - Profile - Microsoft Edge' after it."""
        import re
        m = re.search(r"PM y=(\d+) dx=(-?\d+)", self.title())
        return (int(m.group(1)), int(m.group(2))) if m else (None, None)

    def box(self):
        from pacman_ai.winapp import uia
        try:
            return next((e for e in uia.elements(self.hwnd, 400)["elements"] if e.get("name") == "Pakman drag box"), None)
        except uia.UiaError:
            return None

    def test_drag_moves_the_box_and_the_wheel_scrolls_the_page(self):
        from pacman_ai.computer import mouse
        b = wait_for(self.box, 30, 1)                          # Chromium builds its UIA tree once a client asks
        self.assertIsNotNone(b, "UIA never found the page's box")
        x, y, w, h = b["rect"]
        cx, cy = x + w // 2, y + h // 2
        out = self.app.registry.get("mouse.drag").fn(x1=cx, y1=cy, x2=cx + 200, y2=cy)
        wait_for(lambda: self.state()[1], 8)
        dx = self.state()[1]
        self.assertTrue(dx, f"the page saw no drag; tool said {out!r}; title {self.title()!r}")
        self.assertTrue(150 <= dx <= 250, f"dragged {dx}px, expected about 200")
        b2 = wait_for(self.box, 5)
        self.assertGreater(b2["rect"][0], x + 150)               # UIA sees the box where the page put it
        # the wheel: point at the page, scroll down 5 notches
        mouse.move(cx + 300, cy + 250)
        out = self.app.registry.get("mouse.scroll").fn(direction="down", amount=5)
        scrolled = wait_for(lambda: self.state()[0], 8) or 0
        self.assertGreater(scrolled, 100, f"the page didn't scroll; tool said {out!r}; title {self.title()!r}")
        self.app.registry.get("mouse.scroll").fn(direction="up", amount=5)
        back = wait_for(lambda: self.state()[0] == 0, 8)
        self.assertTrue(back, f"scrolling up didn't return to the top: {self.title()!r}")
        print(f"\nREAL DRAG + WHEEL: the page saw a {dx}px drag and scrolled {scrolled}px down and back (Edge, SendInput)")


if __name__ == "__main__":
    unittest.main()
