import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

from base import PMCase
from pacman_ai.computer import screendiff, uitree
from pacman_ai.intel.layouts import Layouts, app_key, clean_label
from pacman_ai.intel.screen_agent import ScreenAgent

TMP = Path(tempfile.mkdtemp())


def png(w=96, h=64, color=(30, 30, 30), rect=None, rect_color=(250, 250, 250), name=None, ctype=2, filt=0):
    """A real PNG. rect=(x,y,w,h) paints a block. filt exercises PNG row filters (0 none, 1 sub, 2 up)."""
    px = [[color] * w for _ in range(h)]
    if rect:
        rx, ry, rw, rh = rect
        for y in range(ry, min(h, ry + rh)):
            for x in range(rx, min(w, rx + rw)):
                px[y][x] = rect_color
    bpp = 3 if ctype == 2 else 4 if ctype == 6 else 1
    def enc(c):
        return bytes(c) if ctype == 2 else bytes(c) + b"\xff" if ctype == 6 else bytes([c[0]])
    raw = b""
    prev = bytes(w * bpp)
    for row in px:
        line = b"".join(enc(c) for c in row)
        if filt == 1:
            f = bytearray(line)
            for i in range(len(f) - 1, bpp - 1, -1):
                f[i] = (f[i] - f[i - bpp]) & 255
            raw += b"\x01" + bytes(f)
        elif filt == 2:
            raw += b"\x02" + bytes((a - b) & 255 for a, b in zip(line, prev))
        else:
            raw += b"\x00" + line
        prev = line
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    p = TMP / (name or f"p{len(list(TMP.iterdir()))}.png")
    p.write_bytes(data)
    return str(p)


class Diff(unittest.TestCase):
    def test_identical_and_changed(self):
        a, b = png(), png()
        self.assertFalse(screendiff.changed(a, b))
        self.assertTrue(screendiff.changed(a, png(rect=(10, 10, 40, 30))))
        self.assertTrue(screendiff.changed(a, png(color=(200, 200, 200))))

    def test_tiny_flicker_ignored(self):
        self.assertFalse(screendiff.changed(png(), png(rect=(5, 5, 1, 2))))      # blinking cursor / clock tick

    def test_filters_and_colour_types_agree(self):
        base = screendiff.signature(png(rect=(20, 10, 30, 30), filt=0))
        self.assertEqual(base, screendiff.signature(png(rect=(20, 10, 30, 30), filt=1)))
        self.assertEqual(base, screendiff.signature(png(rect=(20, 10, 30, 30), filt=2)))
        self.assertIsNotNone(screendiff.signature(png(ctype=6)))
        self.assertIsNotNone(screendiff.signature(png(ctype=0)))

    def test_unreadable_png_falls_back_to_bytes(self):
        a = TMP / "hdr_only_a.png"
        a.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 30)
        b = TMP / "hdr_only_b.png"
        b.write_bytes(b"\x89PNG\r\n\x1a\n" + b"y" * 30)
        self.assertIsNone(screendiff.signature(str(a)))
        self.assertTrue(screendiff.changed(str(a), str(b)))
        self.assertFalse(screendiff.changed(str(a), str(a)))
        self.assertIsNone(screendiff.signature("/no/such/file.png"))


NODES = [
    {"role": "push button", "name": "Save", "x": 100, "y": 50, "w": 60, "h": 20, "states": {"showing", "enabled"}, "app": "Editor"},
    {"role": "push button", "name": "Cancel", "x": 170, "y": 50, "w": 60, "h": 20, "states": {"showing", "enabled"}},
    {"role": "push button", "name": "Hidden", "x": 100, "y": 90, "w": 60, "h": 20, "states": {"enabled"}},      # not showing
    {"role": "push button", "name": "Offscreen", "x": 5000, "y": 90, "w": 60, "h": 20, "states": {"showing", "enabled"}},
    {"role": "push button", "name": "", "x": 10, "y": 10, "w": 20, "h": 20, "states": {"showing", "enabled"}},    # nameless
    {"role": "entry", "name": "", "x": 10, "y": 200, "w": 200, "h": 24, "states": {"showing", "enabled", "focused", "editable"}},
    {"role": "push button", "name": "Disabled thing", "x": 10, "y": 300, "w": 60, "h": 20, "states": {"showing"}},
    {"role": "panel", "name": "Just a panel", "x": 0, "y": 0, "w": 500, "h": 500, "states": {"showing", "enabled"}},
    {"role": "dialog", "name": "Unsaved changes", "x": 50, "y": 20, "w": 300, "h": 200, "states": {"showing", "enabled"}},
    {"role": "push button", "name": "Save", "x": 100, "y": 50, "w": 60, "h": 20, "states": {"showing", "enabled"}},  # duplicate
]


class Tree(unittest.TestCase):
    def test_build_filters_and_numbers(self):
        els = uitree.build(NODES, (1920, 1080))
        names = [(e.role, e.name) for e in els]
        self.assertIn(("push button", "Save"), names)
        self.assertNotIn(("push button", "Hidden"), names)
        self.assertNotIn(("push button", "Offscreen"), names)
        self.assertFalse(any(e.role == "panel" for e in els))
        self.assertEqual(sum(1 for e in els if e.name == "Save"), 1)               # duplicates collapsed
        self.assertEqual([e.id for e in els], list(range(1, len(els) + 1)))
        entry = next(e for e in els if e.role == "entry")
        self.assertIn("focused", entry.flags)
        self.assertIn("disabled", next(e for e in els if e.name == "Disabled thing").flags)
        self.assertEqual(next(e for e in els if e.name == "Save").center, (130, 60))
        self.assertEqual(len(uitree.dialogs(els)), 1)

    def test_find_ranks_exact_first_and_skips_disabled(self):
        els = uitree.build(NODES, (1920, 1080))
        self.assertEqual(uitree.find(els, "save")[0].name, "Save")
        self.assertEqual(uitree.find(els, "cancel button")[0].name, "Cancel")
        self.assertEqual(uitree.find(els, "disabled thing"), [])
        self.assertEqual(uitree.find(els, "zzz"), [])

    def test_render_and_limits(self):
        many = [{"role": "link", "name": f"l{i}", "x": i, "y": i, "w": 5, "h": 5, "states": {"showing"}} for i in range(200)]
        self.assertEqual(len(uitree.build(many, limit=80)), 80)
        self.assertIn("[1] push button 'Save' at (130,60)", uitree.render(uitree.build(NODES)))

    def test_snapshot_degrades_gracefully(self):
        self.assertIsInstance(uitree.snapshot((100, 100)), list)                   # [] when pyatspi is missing


class Layout(PMCase):
    def test_keys_and_labels(self):
        self.assertEqual(app_key("Inbox - Mozilla Firefox"), "mozilla firefox")
        self.assertEqual(app_key(""), "")
        self.assertEqual(clean_label("Download button!"), "download button")
        self.assertEqual(clean_label("x"), "")
        self.assertEqual(clean_label("a very long label with way too many words here"), "")

    def test_remember_average_and_hint(self):
        L = Layouts(self.make_app().db)
        self.assertTrue(L.remember("Tab - Firefox", "downloads", 1800, 80, (1920, 1080)))
        L.remember("Other - Firefox", "downloads", 1700, 80, (1920, 1080))
        h = L.hints("Whatever - Firefox", (1000, 500))
        self.assertIn("'downloads'", h)
        self.assertEqual(L.hints("Unknown App", (1000, 500)), "")
        self.assertFalse(L.remember("", "x y", 1, 1, (10, 10)))
        L.clear()
        self.assertEqual(L.hints("Firefox", (10, 10)), "")


class FakeRouter:
    def __init__(self, replies):
        self.replies, self.systems = list(replies), []

    def complete(self, messages, system, hint="", images=None, max_tokens=0, temperature=0, json_mode=False, local_only=False):
        self.systems.append(system)
        r = self.replies.pop(0) if self.replies else {"action": "fail", "reason": "script ended"}
        return SimpleNamespace(text=json.dumps(r), backend="anthropic")


class Agent(PMCase):
    def make(self, replies, shots, titles=None, elements=None, layouts=None, size=(96, 64), approve=True):
        done, shots_iter, titles_iter = [], iter(shots), iter(titles or ["App"])
        last = {"t": "App"}
        router = FakeRouter(replies)
        def title():
            last["t"] = next(titles_iter, last["t"])
            return last["t"]
        def cap():
            return next(shots_iter, shots[-1])
        ag = ScreenAgent(self.make_app().cfg, router, cap, lambda: size, title, lambda t, a: (done.append((t, a)) or (True, "ok")),
                         lambda: False, sleep=lambda s: None, tree=(lambda scr: elements) if elements is not None else None, layouts=layouts)
        self.asked = []
        ag.authorize_action = lambda label: (self.asked.append(label) or approve)   # the user's answer to the separate approval
        return ag, router, done

    def test_consequential_click_asks_and_no_means_no(self):
        els = [e for e in uitree.build(NODES, (1920, 1080)) if e.name == "Save"]
        ag, _router, done = self.make([{"action": "click_element", "id": 1, "why": "save"}, {"action": "done", "summary": "ok"}], [png()],
                                      elements=els, approve=False)
        self.assertIn("separate approval was not granted", ag.run("save the file"))
        self.assertEqual(done, [])                                  # nothing was clicked
        self.assertEqual(self.asked, ["Save"])

    def test_click_element_uses_exact_centre(self):
        els = [e for e in uitree.build(NODES, (1920, 1080)) if e.name == "Save"]
        a, b = png(), png(rect=(10, 10, 40, 30))
        ag, router, done = self.make([{"action": "click_element", "id": 1, "why": "save"}, {"action": "done", "summary": "ok"}], [a, a, b], elements=els)
        self.assertIn("Done", ag.run("save the file"))
        self.assertEqual(done[0][0], "ui.invoke")                                  # UI Automation pattern on the real control, by name
        self.assertEqual(done[0][1]["name"], "Save")
        self.assertIn("[1] push button 'Save'", router.systems[0])
        self.assertIn("click_element", router.systems[0])

    def test_unknown_element_id_is_rejected_without_clicking(self):
        ag, _, done = self.make([{"action": "click_element", "id": 99}, {"action": "done", "summary": "x"}], [png()], elements=[])
        ag.run("g")
        self.assertEqual(done, [])

    def test_no_effect_is_flagged_then_stuck_stop(self):
        same = png()
        ag, router, done = self.make([{"action": "click", "x": 10, "y": 10}] * 8, [same] * 20)
        out = ag.run("g", max_steps=12)
        self.assertIn("Stuck", out)
        self.assertEqual(len(done), 5)                                          # stopped after 5 useless clicks, not 12
        self.assertTrue(any("did NOT change" in s or "NO effect" in s for s in router.systems))
        self.assertTrue(any("WARNING: your last" in s and "NO effect" in s for s in router.systems))

    def test_slow_page_gets_a_second_look_before_failing(self):
        a, b = png(), png(rect=(10, 10, 40, 30))
        # step1 capture a; after click: capture a (unchanged) -> wait -> capture b (changed): not a failure
        ag, router, done = self.make([{"action": "click", "x": 10, "y": 10}, {"action": "done", "summary": "ok"}], [a, a, b])
        self.assertIn("Done", ag.run("g"))
        self.assertFalse(any("WARNING" in s for s in router.systems))

    def test_popup_window_change_and_dialog_are_called_out(self):
        els = [e for e in uitree.build(NODES, (96, 64)) if e.dialog or e.name == "Cancel"]
        a, b = png(), png(rect=(0, 0, 60, 40))
        ag, router, _ = self.make([{"action": "click", "x": 5, "y": 5}, {"action": "done", "summary": "x"}], [a, b], titles=["Editor", "Unsaved - Dialog"], elements=els)
        ag.run("g")
        second = router.systems[1]
        self.assertIn("window changed from 'Editor'", second)
        self.assertIn("A dialog/alert is open", second)

    def test_successful_click_is_remembered_and_hinted_next_time(self):
        L = Layouts(self.make_app().db)
        a, b = png(), png(rect=(10, 10, 40, 30))
        ag, router, _ = self.make([{"action": "click", "x": 48, "y": 32, "why": "downloads button"}, {"action": "done", "summary": "x"}],
                                  [a, b], titles=["Page - Firefox"], layouts=L)
        ag.run("open downloads")
        ag2, router2, _ = self.make([{"action": "done", "summary": "x"}], [png()], titles=["Other - Firefox"], layouts=L)
        ag2.run("again")
        self.assertIn("'downloads button' near (", router2.systems[0])

    def test_failed_clicks_are_not_remembered(self):
        L = Layouts(self.make_app().db)
        a = png()
        ag, _, _ = self.make([{"action": "click", "x": 5, "y": 5, "why": "ghost button"}, {"action": "done", "summary": "x"}], [a, a, a], titles=["X - App"], layouts=L)
        ag.run("g")
        self.assertEqual(L.hints("X - App", (96, 64)), "")

    def test_accessibility_crash_does_not_stop_the_agent(self):
        ag, _, _ = self.make([{"action": "done", "summary": "fine"}], [png()])
        ag.tree = lambda screen: (_ for _ in ()).throw(RuntimeError("bus died"))
        self.assertIn("Done", ag.run("g"))


if __name__ == "__main__":
    unittest.main()


class UiTools(PMCase):
    def test_tools_registered_and_explain_missing_dependency(self):
        app = self.make_app()
        for t in ("ui.elements", "ui.click"):
            self.assertIsNotNone(app.registry.get(t))
        if not uitree.available():
            r = app.registry.call("ui.elements", {})
            self.assertFalse(r.ok)
            self.assertIn("UI Automation", r.output)                       # honest, and never a Linux package hint

    def test_click_by_name_uses_snapshot(self):
        app = self.make_app()
        from pacman_ai import tools
        from pacman_ai.computer import mouse
        els = uitree.build(NODES, (1920, 1080))
        clicks = []
        orig = (uitree.available, uitree.snapshot, mouse.click, mouse.screen_size)
        uitree.available, uitree.snapshot = (lambda: True), (lambda *a, **k: els)
        mouse.click, mouse.screen_size = (lambda x, y, b=1, d=False: clicks.append((x, y, b, d))), (lambda: (1920, 1080))
        from pacman_ai.winapp import uia
        orig_at = uia.element_at                      # the click is checked against what is REALLY at that point: here the fake Save
        uia.element_at = lambda x, y: {"window": {}, "element": {"type": "Button", "name": "Save"}}
        self.addCleanup(setattr, uia, "element_at", orig_at)
        try:
            from base import AlwaysYes
            from pacman_ai.ext.registry import CallContext
            r = app.registry.call("ui.click", {"name": "Save"}, CallContext(approver=AlwaysYes()))
            self.assertTrue(r.ok, r.output)
            self.assertEqual(clicks, [(130, 60, 1, False)])
            r2 = app.registry.call("ui.click", {"name": "nonexistent"}, CallContext(approver=AlwaysYes()))
            self.assertFalse(r2.ok)
            self.assertEqual(len(clicks), 1)
            self.assertIn("Save", app.registry.call("ui.elements", {}).output)
        finally:
            uitree.available, uitree.snapshot, mouse.click, mouse.screen_size = orig

    def test_intent_rules_dont_steal_coordinate_clicks(self):
        from pacman_ai.core.offline import intent
        self.assertEqual(intent("click save")["tool"], "ui.click")
        self.assertEqual(intent("what are the buttons on the screen")["tool"], "ui.elements")
        self.assertEqual(intent("what's on my screen")["tool"], "eyes.explain")         # reads the screen (OCR) AND explains it (v4.2.x, user: "actually tell me what it is")
