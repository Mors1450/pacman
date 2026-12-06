import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from base import AlwaysYes, PMCase
from pacman_ai.computer import docs, mouse
from pacman_ai.intel.screen_agent import ScreenAgent, parse_action, png_size


def fake_png(w=200, h=100):
    d = Path(tempfile.mkdtemp()) / "s.png"
    d.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00")
    return str(d)


class FakeRouter:
    def __init__(self, replies, backend="anthropic"):
        self.replies, self.backend, self.calls = list(replies), backend, []

    def complete(self, messages, system, hint="", images=None, max_tokens=0, temperature=0, json_mode=False):
        self.calls.append((messages[-1]["content"], system, images))
        r = self.replies.pop(0) if self.replies else {"action": "fail", "reason": "script ended"}
        return SimpleNamespace(text=r if isinstance(r, str) else json.dumps(r), backend=self.backend)


def make_agent(app, replies, title="Firefox", est=lambda: False, backend="anthropic", size=(400, 200)):
    done = []
    router = FakeRouter(replies, backend)
    ag = ScreenAgent(app.cfg, router, lambda: fake_png(200, 100), lambda: size, lambda: title,
                     lambda tool, args: (done.append((tool, args)) or (True, "ok")), est, sleep=lambda s: None)
    return ag, router, done


class MouseTools(unittest.TestCase):
    @__import__("unittest").skipIf(__import__("os").name == "nt", "xdotool is the Linux mouse backend; Windows uses user32 (see test_v84)")
    def test_bounds_and_buttons_validated_before_running(self):
        calls = []
        orig = mouse._xdo
        mouse._xdo = lambda *a, **k: (calls.append(a), "400 200" if a[0] == "getdisplaygeometry" else "")[1]
        try:
            self.assertIn("clicked left", mouse.click(10, 20))
            self.assertIn(("mousemove", "10", "20", "click", "1"), calls)
            self.assertIn("double-clicked", mouse.click(10, 20, double=True))
            with self.assertRaises(ValueError):
                mouse.click(9999, 5)                       # off screen: never sent to xdotool
            with self.assertRaises(ValueError):
                mouse.click(5, 5, button=9)
            with self.assertRaises(ValueError):
                mouse.scroll("sideways")
            self.assertIn("scrolled down 30", mouse.scroll("down", 500))
        finally:
            mouse._xdo = orig


class ScreenAgentLoop(PMCase):
    def test_parse_action(self):
        self.assertEqual(parse_action('ok {"action": "click", "x": 1, "y": 2}')["action"], "click")
        self.assertIsNone(parse_action('{"action": "rm -rf"}'))
        self.assertIsNone(parse_action("nope"))
        self.assertEqual(png_size(fake_png(321, 123)), (321, 123))

    def test_clicks_are_scaled_and_task_finishes(self):
        app = self.make_app()
        ag, router, done = make_agent(app, [{"action": "click", "x": 50, "y": 20}, {"action": "type", "text": "hello"}, {"action": "done", "summary": "opened it"}])
        out = ag.run("open the thing")
        self.assertEqual(done[0], ("mouse.click", {"x": 100, "y": 40, "button": 1, "double": False}))   # screenshot 200px -> screen 400px
        self.assertEqual(done[1][0], "app.type")
        self.assertIn("opened it", out)
        self.assertIn("DATA", router.calls[0][1])                       # injection warning is in the prompt
        self.assertTrue(router.calls[0][2])                             # screenshot was attached

    def test_refuses_to_type_into_terminals(self):
        app = self.make_app()
        ag, _, done = make_agent(app, [{"action": "type", "text": "sudo rm -rf /"}, {"action": "key", "combo": "Return"}, {"action": "done", "summary": "x"}], title="root@kali: ~ - Terminal")
        out = ag.run("do stuff")
        self.assertEqual(done, [])
        self.assertIn("terminal", out.lower())
        ag2, _, done2 = make_agent(app, [{"action": "click", "x": 1, "y": 1}, {"action": "done", "summary": "ok"}], title="root@kali: ~ - Terminal")
        ag2.run("click only")
        self.assertEqual(len(done2), 1)                                  # clicking is still fine

    def test_needs_vision_model_stops_on_estop_and_step_limit(self):
        app = self.make_app()
        ag, _, done = make_agent(app, [], backend="offline")
        self.assertIn("vision-capable", ag.run("x"))
        ag, _, done = make_agent(app, [{"action": "click", "x": 1, "y": 1}] * 50, est=lambda: True)
        self.assertIn("emergency stop", ag.run("x"))
        self.assertEqual(done, [])
        ag, _, done = make_agent(app, [{"action": "click", "x": 1, "y": 1}] * 50)
        self.assertIn("Stopped after 3 steps", ag.run("x", max_steps=3))
        self.assertEqual(len(done), 3)

    def test_wiring_always_asks_the_user_and_inner_actions_are_guarded(self):
        app = self.make_app()
        app.cfg.set("security.autonomy", "autonomous")
        self.assertEqual(app.guardian.check(app.registry.get("screen.agent"), {"goal": "x"}).verdict, "ask")   # HIGH: always asks
        ok, out = app._screen_exec("fs.delete", {"path": "/tmp/nothing-here"})                                # HIGH inside the agent: refused
        self.assertFalse(ok)
        app.guardian.emergency_stop("t")
        ok, out = app._screen_exec("mouse.position", {})
        self.assertFalse(ok)
        self.assertTrue(app.registry.get("screen.read").untrusted)
        self.assertTrue(app.registry.get("vision.look").untrusted)


class DocReading(PMCase):
    def test_docx_pptx_text_and_unknown(self):
        d = Path(self.home)
        w = d / "hw.docx"
        with zipfile.ZipFile(w, "w") as z:
            z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Problem 1: solve x&amp;y</w:t></w:r></w:p><w:p><w:r><w:t>Due Friday</w:t></w:r></w:p></w:document>")
        out = docs.read(str(w))
        self.assertIn("Problem 1: solve x&y", out)
        self.assertIn("Due Friday", out)
        p = d / "s.pptx"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("ppt/slides/slide2.xml", "<a:p><a:t>second</a:t></a:p>")
            z.writestr("ppt/slides/slide1.xml", "<a:p><a:t>first</a:t></a:p>")
        t = docs.read(str(p))
        self.assertLess(t.index("first"), t.index("second"))
        (d / "n.txt").write_text("x" * 50, encoding="utf-8")
        self.assertIn("truncated", docs.read(str(d / "n.txt"), max_chars=10))
        (d / "a.exe").write_bytes(b"MZ")
        with self.assertRaises(ValueError):
            docs.read(str(d / "a.exe"))
        r = self.make_app().registry.call("doc.read", {"path": str(w)}, __import__("pacman_ai.ext.registry", fromlist=["CallContext"]).CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok and r.untrusted)


if __name__ == "__main__":
    unittest.main()
