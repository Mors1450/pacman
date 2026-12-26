"""Telegram voice notes (blueprint 476): off by default, transcribed on this PC, recording deleted, a voice note can ask or
stop but never approve. Telegram is a local fake server; the Whisper model is a scripted fake (labelled MOCK) that checks
it was handed the real downloaded file."""
import json
import os
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from base import PMCase
from pacman_ai.ext.phone import PhoneBridge

PAIRED = 4242
AUDIO = b"OggS\x00fake-opus-voice-note" * 50


class FakeTelegram(BaseHTTPRequestHandler):
    sent: list = []
    files: list = []
    file_path = "voice/file_12.oga"

    def log_message(self, *a):
        pass

    def _send(self, obj=None, raw=None):
        data = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        method = self.path.rsplit("/", 1)[-1]
        if method == "sendMessage":
            FakeTelegram.sent.append(body)
            return self._send({"ok": True, "result": {}})
        if method == "getFile":
            FakeTelegram.files.append(body.get("file_id"))
            return self._send({"ok": True, "result": {"file_id": body.get("file_id"), "file_size": len(AUDIO),
                                                      "file_path": FakeTelegram.file_path}})
        return self._send({"ok": False})

    def do_GET(self):
        FakeTelegram.files.append(self.path)
        return self._send(raw=AUDIO)


class FakeWhisper:                                     # MOCK speech model
    def __init__(self, text):
        self.text, self.paths = text, []

    def transcribe(self, path, **kw):
        self.paths.append(path)
        assert os.path.isfile(path) and open(path, "rb").read() == AUDIO, "not handed the downloaded recording"
        seg = types.SimpleNamespace(text=self.text, no_speech_prob=0.05)
        return iter([seg]), types.SimpleNamespace(duration=4.0)


class Voice(PMCase):
    def setUp(self):
        super().setUp()
        FakeTelegram.sent, FakeTelegram.files, FakeTelegram.file_path = [], [], "voice/file_12.oga"
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeTelegram)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.app = self.make_app()
        self.bridge = PhoneBridge(self.app, api_base=f"http://127.0.0.1:{self.srv.server_address[1]}")
        self.bridge.token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        self.app.cfg.set("phone.chat_ids", [PAIRED])
        self.asked = []
        self.app.ask = lambda text, approver=None, source="": (self.asked.append((text, source)),
                                                               types.SimpleNamespace(answer="done: " + text))[1]

    def use(self, text):
        from pacman_ai.interface.stt import WhisperEars
        fake = FakeWhisper(text)
        self.bridge._ears = WhisperEars(self.app.cfg, factory=lambda: fake)
        return fake

    def voice(self, secs=4, chat=PAIRED, size=None):
        self.bridge.handle({"update_id": 1, "message": {"chat": {"id": chat, "type": "private"},
                                                        "voice": {"file_id": "VOICE1", "duration": secs, "mime_type": "audio/ogg",
                                                                  "file_size": size or len(AUDIO)}}})

    def texts(self):
        return [m["text"] for m in FakeTelegram.sent]

    def wait(self, cond, secs=5):
        end = time.time() + secs
        while time.time() < end and not cond():
            time.sleep(0.02)
        end = time.time() + 3
        while self.bridge._busy and time.time() < end:
            time.sleep(0.02)

    def test_off_by_default(self):
        self.assertFalse(self.app.cfg.get("phone.voice_notes", False))
        self.voice()
        self.assertIn("Voice notes are off", self.texts()[-1])
        self.assertEqual(FakeTelegram.files, [])                       # nothing downloaded

    def test_unpaired_chat_is_ignored(self):
        self.app.cfg.set("phone.voice_notes", True)
        self.voice(chat=999)
        self.assertEqual(self.texts(), [])
        self.assertEqual(FakeTelegram.files, [])

    def test_transcribed_locally_asked_and_deleted(self):
        self.app.cfg.set("phone.voice_notes", True)
        fake = self.use("what's on my calendar today")
        self.voice()
        self.wait(lambda: any(t.startswith("done:") for t in self.texts()))
        self.assertIn("Heard: \u201cwhat's on my calendar today\u201d", self.texts())
        self.assertEqual(self.asked, [("what's on my calendar today", "phone")])   # same path as a typed message
        self.assertEqual(len(fake.paths), 1)
        self.assertFalse(os.path.exists(fake.paths[0]))                 # the recording is gone
        self.assertTrue(any(str(f).startswith("/file/bot123456:") and f.endswith("voice/file_12.oga") for f in FakeTelegram.files))
        ev = [e for e in self.app.audit.tail(20) if e.get("kind") == "phone_voice"]
        self.assertEqual(len(ev), 1)
        self.assertNotIn("calendar", json.dumps(ev))                   # audit keeps length, not words

    def test_limits_and_bad_paths(self):
        self.app.cfg.set("phone.voice_notes", True)
        self.use("hello")
        self.voice(secs=600)
        self.assertIn("too long", self.texts()[-1])
        self.voice(size=50 * 1024 * 1024)
        self.assertIn("too long", self.texts()[-1])
        self.assertEqual(FakeTelegram.files, [])
        FakeTelegram.file_path = "../../secrets/x.oga"
        self.voice()
        self.wait(lambda: "couldn't turn" in (self.texts() or [""])[-1])
        self.assertIn("unexpected file path", self.texts()[-1])
        self.assertEqual([f for f in FakeTelegram.files if str(f).startswith("/file/")], [])
        self.assertEqual(self.asked, [])

    def test_stop_works_by_voice_but_approve_does_not(self):
        self.app.cfg.set("phone.voice_notes", True)
        self.use("yes")
        dev = f"tg-{PAIRED}"
        hub = self.bridge.hub()
        orig = hub.pending
        hub.pending = lambda d: d == dev or orig(d)
        self.voice()
        self.wait(lambda: any("can't be given by voice" in t for t in self.texts()))
        self.assertTrue(any("can't be given by voice" in t for t in self.texts()))
        self.assertEqual(self.asked, [])
        hub.pending = orig
        self.use("emergency stop")
        self.voice()
        self.wait(lambda: self.app.guardian.estopped)
        self.assertTrue(self.app.guardian.estopped)
        self.assertEqual(self.asked, [])

    def test_unclear_audio(self):
        self.app.cfg.set("phone.voice_notes", True)
        self.use("")
        self.voice()
        self.wait(lambda: any("couldn't make out" in t for t in self.texts()))
        self.assertEqual(self.asked, [])

    def test_page_switch(self):
        from pacman_ai.winapp.gui import GuiApi
        api = GuiApi.__new__(GuiApi)
        api.app = self.app
        self.app.phone = self.bridge
        r = api.phone_action({"action": "settings", "voice_notes": True})
        self.assertTrue(r["voice_notes"])
        self.assertTrue(self.app.cfg.get("phone.voice_notes"))
        self.assertFalse(api.phone_action({"action": "settings", "voice_notes": False})["voice_notes"])
