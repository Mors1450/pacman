"""From the user's 12:37-12:51 log: screen questions answered from the window title, 'needs an API key' while Ollama ran,
a barcode reader asking for a Linux command, 'make yourself smarter' answering in jargon."""
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext


class FromTheLog(PMCase):
    def test_screen_questions_go_to_the_screen_reader_instantly(self):
        from pacman_ai.core import fastpath, offline
        for p in ("what am I looking at", "what does teh search say", "well read it and tell me it", "whats on my screen"):
            it = offline.intent(p)
            self.assertEqual(it["tool"], "eyes.explain", p)
            self.assertIsNotNone(fastpath.plan(p, offline.intent), p)          # no model round trip, no guessing activity.now
        self.assertEqual(offline.intent("give yourself eyes")["tool"], "eyes.get")

    def test_barcode_reader_only_when_asked_and_no_linux_commands_on_windows(self):
        from pacman_ai.ext.registry import explicitly_asked, windows_words
        self.assertFalse(explicitly_asked("eyes.codes", "what does the search say"))
        self.assertTrue(explicitly_asked("eyes.codes", "scan this qr code"))
        w = windows_words("RuntimeError: reading barcodes needs zbar: sudo apt install zbar-tools")
        self.assertNotIn("sudo", w)
        self.assertNotIn("pacman-ai", windows_words("connect one with `pacman-ai brain` please"))

    def test_stuck_model_is_retried_and_never_blamed_on_an_api_key(self):
        from pacman_ai.core import brain as B
        from pacman_ai.core.router import why_no_model
        app = self.make_app()
        ob = app.router.backends["ollama"]
        ob._pick = lambda *a, **k: "qwen3.5:9b"
        sent = []

        def post(url, payload, headers, timeout):
            sent.append(payload)
            if len(sent) == 1:
                raise B.BackendError('HTTP 500: {"error":"prediction aborted, token repeat limit reached"}')
            return {"message": {"content": '{"final": "ok"}'}}
        with mock.patch.object(B, "_post", post):
            out = ob.complete([{"role": "user", "content": "write code"}], "sys", json_mode=True)
        self.assertEqual(out, '{"final": "ok"}')
        self.assertEqual(sent[1]["options"]["repeat_penalty"], 1.2)
        self.assertNotIn("format", sent[1])
        r = type("R", (), {"last_errors": ['ollama: HTTP 500: {"error":"prediction aborted, token repeat limit reached"}']})()
        self.assertNotIn("API key", why_no_model(r))
        self.assertIn("repeating", why_no_model(r))

    def test_make_yourself_smarter_answers_in_plain_words(self):
        app = self.make_app()
        app.evolve.run_once = lambda: {"signals": ["repeated_request failed 571x (other)"], "tuned": [], "learned": ["3 lesson(s) active in my prompt"], "code": ""}
        out = app.registry.call("evolve.run", {}, CallContext(approver=AlwaysYes())).output
        for jargon in ("repeated_request", "Signals", "571", "linux"):
            self.assertNotIn(jargon, out)
        self.assertIn("3 lessons", out)

    def test_old_self_error_study_topics_are_dropped(self):
        app = self.make_app()
        app.curiosity.add("linux how to fix other errors in repeated_request commands")
        app.curiosity.research.gather = lambda *a, **k: []
        app.curiosity.cycle(force_n=2)
        self.assertNotIn("linux how to fix", app.curiosity.agenda())

    def test_eyes_download_picks_a_free_model_and_reports_back(self):
        from pacman_ai.intel.eyesget import EyesGetter, pick
        self.assertEqual(pick(8, 32), "qwen3-vl:8b")
        self.assertEqual(pick(0, 8), "qwen3-vl:2b")
        app = self.make_app()
        import io, json as _j

        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False
        got = []
        app.bus.subscribe(lambda ev: got.append(ev) if ev.get("kind") == "background_done" else None)
        opener = lambda req, timeout=0: Resp(b"\n".join(_j.dumps(x).encode() for x in ({"status": "pulling", "total": 10, "completed": 5}, {"status": "success"})))
        g = EyesGetter(app, opener=opener, hw=(8, 32), installed=lambda: ["qwen3.5:9b"])
        msg = g.start()
        self.assertIn("qwen3-vl:8b", msg)
        self.assertNotIn("API key", msg)
        import time
        for _ in range(50):
            if g.state["done"]:
                break
            time.sleep(0.05)
        self.assertEqual(app.cfg.get("brain.ollama_vision_model"), "qwen3-vl:8b")
        self.assertTrue(any("ready" in e.get("result", "") for e in got))
        self.assertIn("already have eyes", EyesGetter(app, installed=lambda: ["qwen3-vl:8b"]).start())
