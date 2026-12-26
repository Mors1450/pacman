import json
import struct
import threading
import time
import unittest

from base import PMCase
from pacman_ai.computer import cadlab as cad
from pacman_ai.interface import desktop as D
from pacman_ai.interface.voice import capture_utterance


def pcm(level, n=1600):
    return struct.pack("<" + "h" * n, *([level] * n))


class FakeRec:
    def __init__(self, text="open firefox"):
        self.chunks, self.text = 0, text

    def AcceptWaveform(self, data):
        self.chunks += 1
        return False

    def FinalResult(self):
        return json.dumps({"text": self.text})


class Utterance(unittest.TestCase):
    def run_audio(self, levels, **kw):
        it = iter(levels)
        t = [0.0]

        def read():
            t[0] += 0.1
            lv = next(it, None)
            return b"" if lv is None else pcm(lv)
        rec = FakeRec()
        text = capture_utterance(read, rec, now=lambda: t[0], **kw)
        return text, rec.chunks

    def test_stops_after_speech_then_silence(self):
        text, chunks = self.run_audio([100] * 5 + [5000] * 10 + [50] * 40, silence_secs=1.2)
        self.assertEqual(text, "open firefox")
        self.assertLess(chunks, 5 + 10 + 14)                        # stopped ~1.2 s after the voice ended, not at the end of the audio

    def test_waits_through_initial_silence_and_brief_pauses(self):
        text, chunks = self.run_audio([50] * 30 + [5000] * 5 + [50] * 6 + [5000] * 5 + [50] * 30, silence_secs=1.2)
        self.assertGreaterEqual(chunks, 30 + 5 + 6 + 5)             # a 0.6 s pause inside a sentence doesn't cut it off

    def test_gives_up_when_nobody_speaks(self):
        text, chunks = self.run_audio([50] * 500, max_secs=3.0)
        self.assertLessEqual(chunks, 31)

    def test_stream_end(self):
        self.assertEqual(self.run_audio([])[0], "open firefox")


class Hotkeys(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(D.parse_hotkey("Ctrl+Alt+Space"), "<ctrl>+<alt>+<space>")
        self.assertEqual(D.parse_hotkey("super + shift + p"), "<cmd>+<shift>+p")
        self.assertEqual(D.parse_hotkey("<ctrl>+<f9>"), "<ctrl>+<f9>")
        for bad in ("", "space", "Ctrl+", "Ctrl+Banana", "Hyper+x", "Ctrl+Ctrl+x", "Ctrl+Alt+$"):
            with self.assertRaises(ValueError, msg=bad):
                D.parse_hotkey(bad)

    def test_start_hotkey_explains_instead_of_crashing(self):
        class C:
            push_to_talk = staticmethod(lambda: None)
        r = D.start_hotkey(C(), "nonsense")
        self.assertIsInstance(r, str)
        r = D.start_hotkey(C(), "Ctrl+Alt+Space")                     # Windows RegisterHotKey; off Windows it explains instead of crashing
        if __import__("os").name != "nt":
            self.assertIn("Windows only", r)
        elif not isinstance(r, str):
            r.stop()


class Controller(PMCase):
    def wait(self, cond, secs=5):
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_submit_runs_the_assistant_and_records_messages(self):
        app = self.make_app()
        app.router.backends = {"offline": app.router.backends["offline"]}
        c = D.DesktopController(app)
        self.assertTrue(c.submit("what time is it"))
        self.assertTrue(self.wait(lambda: not c.busy and any(m.who == "pacman" for m in c.messages)))
        self.assertEqual([m.who for m in c.messages][:2], ["system", "you"])
        self.assertFalse(c.submit("   "))

    def test_busy_blocks_second_request(self):
        app = self.make_app()
        app.router.backends = {"offline": app.router.backends["offline"]}
        gate = threading.Event()
        real = app.ask
        app.ask = lambda *a, **k: (gate.wait(5), real(*a, **k))[1]
        c = D.DesktopController(app)
        self.assertTrue(c.submit("what time is it"))
        self.assertFalse(c.submit("and again"))
        self.assertTrue(any("Still working" in m.text for m in c.messages))
        gate.set()
        self.assertTrue(self.wait(lambda: not c.busy))

    def test_failure_is_explained_in_plain_words(self):
        app = self.make_app()
        app.ask = lambda *a, **k: (_ for _ in ()).throw(ModuleNotFoundError("No module named 'psutil'"))
        c = D.DesktopController(app)
        c.submit("hi")
        self.assertTrue(self.wait(lambda: not c.busy))
        self.assertIn("py -m pip install psutil", c.messages[-1].text)

    def test_approval_flow_allow_and_deny(self):
        app = self.make_app()
        c = D.DesktopController(app)
        from pacman_ai.security.approvals import ApprovalRequest
        results = []
        req = ApprovalRequest(tool="terminal.run", summary="run ls", level=3, reason="shell")
        for answer in (True, False):
            t = threading.Thread(target=lambda: results.append(c.approver.request(req)))
            t.start()
            self.assertTrue(self.wait(lambda: c.pending_approval() is not None))
            self.assertEqual(c.pending_approval()["tool"], "terminal.run")
            c.answer_approval(answer)
            t.join(3)
        self.assertEqual(results, [True, False])
        self.assertIsNone(c.pending_approval())

    def test_approval_times_out_as_decline(self):
        app = self.make_app()
        c = D.DesktopController(app)
        c.approver.timeout = 0.1
        from pacman_ai.security.approvals import ApprovalRequest
        self.assertFalse(c.approver.request(ApprovalRequest(tool="x", summary="s", level=3, reason="r")))

    def test_emergency_stop_declines_everything_waiting_and_resumes(self):
        app = self.make_app()
        c = D.DesktopController(app)
        from pacman_ai.security.approvals import ApprovalRequest
        out = []
        ts = [threading.Thread(target=lambda: out.append(c.approver.request(ApprovalRequest(tool="x", summary="s", level=3, reason="r")))) for _ in range(3)]
        [t.start() for t in ts]
        self.assertTrue(self.wait(lambda: c._approvals.qsize() + (1 if c._current else 0) + (1 if c.pending_approval() else 0) >= 1))
        time.sleep(0.2)
        c.emergency_stop()
        [t.join(3) for t in ts]
        self.assertEqual(out, [False, False, False])
        self.assertTrue(app.guardian.estopped)
        self.assertIn("STOPPED", c.status_line())
        c.resume()
        self.assertFalse(app.guardian.estopped)
        self.assertIn("ready", c.status_line())

    def test_push_to_talk(self):
        app = self.make_app()
        app.router.backends = {"offline": app.router.backends["offline"]}
        spoken = []
        c = D.DesktopController(app, listen=lambda: "what time is it", speak=spoken.append)
        self.assertTrue(c.push_to_talk())
        self.assertTrue(self.wait(lambda: spoken))
        self.assertTrue(any(m.who == "you" and m.text == "what time is it" for m in c.messages))
        silent = D.DesktopController(app, listen=lambda: "")
        silent.push_to_talk()
        self.assertTrue(self.wait(lambda: any("didn't catch" in m.text for m in silent.messages)))
        none = D.DesktopController(app)
        self.assertFalse(none.push_to_talk())
        self.assertIn("voice-setup", none.messages[-1].text)

    def test_events_show_up(self):
        app = self.make_app()
        c = D.DesktopController(app)
        app.bus.publish("reminder", text="stand up")
        app.bus.publish("alert", sev="high", source="monitor", message="odd thing")
        texts = " | ".join(m.text for m in c.messages)
        self.assertIn("stand up", texts)
        self.assertIn("odd thing", texts)

    def test_window_falls_back_when_tk_is_missing(self):
        try:
            import tkinter  # noqa: F401
            self.skipTest("tkinter is installed here")
        except ImportError:
            pass
        import io
        from contextlib import redirect_stdout
        app = self.make_app()
        called = []
        from pacman_ai import cli
        real = cli.cmd_hud
        cli.cmd_hud = lambda a: called.append(1) or 0
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(D.run_window(app), 0)
        finally:
            cli.cmd_hud = real
        self.assertIn("web dashboard", buf.getvalue())                           # falls back honestly, no Linux package hint
        self.assertEqual(called, [1])


class Designs(unittest.TestCase):
    def test_enclosure_volume_and_bounds(self):
        import math
        scad, mesh = cad.d_enclosure(80, 60, 30, 2.4, 3.0, 7.0, 8.0)
        w, d, h, t = 80, 60, 30, 2.4
        expected = w * d * h - (w - 2 * t) * (d - 2 * t) * (h - t) + 4 * math.pi * (3.5 ** 2 - 1.5 ** 2) * 8
        self.assertAlmostEqual(cad.signed_volume(mesh), expected, delta=expected * 0.01)
        self.assertEqual(cad.bounds(mesh), ((0, 80.0), (0, 60.0), (0, 30.0)))
        self.assertEqual(scad.count("{"), scad.count("}"))
        self.assertIn("posts=[", scad)
        self.assertIn("// lid", scad)

    def test_pi_case_matches_the_board(self):
        scad, mesh = cad.d_pi_case(26, 2.4, 1.0)
        (x0, x1), (y0, y1), (z0, z1) = cad.bounds(mesh)
        self.assertAlmostEqual(x1, 85 + 2 * 3.4, places=3)
        self.assertAlmostEqual(y1, 56 + 2 * 3.4, places=3)
        self.assertEqual(z1, 26)
        self.assertIn("58", scad)
        self.assertIn("M2.5", scad)
        self.assertIn("No port cut-outs", scad)
        self.assertEqual(scad.count("{"), scad.count("}"))
        self.assertGreater(cad.signed_volume(mesh), 0)
        for bad in ({"height": 5}, {"wall": 9}):
            with self.assertRaises(cad.CadError):
                cad.d_pi_case(**bad)

    def test_hinge(self):
        scad, mesh = cad.d_hinge(40, 30, 3, 3.0, 0.4)
        self.assertGreater(cad.signed_volume(mesh), 0)
        (x0, x1), _, (z0, z1) = cad.bounds(mesh)
        self.assertEqual((z0, z1), (0.0, 30.0))
        self.assertIn("Print 2 leaves + 1 pin", scad)
        self.assertEqual(scad.count("{"), scad.count("}"))
        with self.assertRaises(cad.CadError):
            cad.d_hinge(length=15, pin=8)

    def test_validation(self):
        for kind, bad in (("enclosure", {"width": 10}), ("enclosure", {"post": 3, "screw": 3}), ("enclosure", {"post_height": 40}),
                          ("enclosure", {"width": 25, "post": 14, "screw": 3, "post_height": 5}), ("hinge", {"pin": 20}), ("pi_case", {"wall": 0.1})):
            with self.assertRaises(cad.CadError, msg=str((kind, bad))):
                cad.design(kind, bad)


class DesignFiles(PMCase):
    def test_design_mentions_lid_and_writes_files(self):
        import os
        out = cad.design("pi_case", {}, "mypi")
        for ext in (".scad", ".stl", ".svg"):
            self.assertTrue(os.path.exists(os.path.join(self.home, "cad", "mypi" + ext)))
        self.assertIn("lid", out)
        self.assertIn("pin", cad.design("hinge", {}, "h"))

    def test_phrases(self):
        from pacman_ai.core import offline
        self.assertEqual(offline.intent("design me a raspberry pi case")["args"]["kind"], "pi_case")
        self.assertEqual(offline.intent("make a case called boxy")["args"], {"kind": "enclosure", "name": "boxy"})


if __name__ == "__main__":
    unittest.main()
