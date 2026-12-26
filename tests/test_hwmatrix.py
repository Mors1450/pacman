"""Hardware matrix (blueprint 583): a real audio-check result is recorded per item with its date; Windows' device list is only
ever DETECTED. The audio steps and the inventory are labelled sample data; the store and the formatting are real."""
from base import PMCase
from pacman_ai.core import offline
from pacman_ai.winapp.hwmatrix import HardwareMatrix

STEPS = [{"n": 1, "status": "pass", "detail": "Microphone (USB)"}, {"n": 3, "status": "pass", "detail": "peak 4200"},
         {"n": 5, "status": "fail", "detail": "heard nothing"}, {"n": 7, "status": "warn", "detail": "no answer"},
         {"n": 2, "status": "pass", "detail": "opens"}]
INV = {"displays": [{"name": "NVIDIA GeForce RTX 3060"}], "bluetooth": [{"name": "Intel Wireless Bluetooth"}], "cameras": []}


class Matrix(PMCase):
    def test_verified_failed_detected_not_checked(self):
        app = self.make_app()
        m = HardwareMatrix(app.db)
        self.assertIn("Microphone present", m.describe({}))
        self.assertTrue(all(st == "NOT CHECKED" for item, st, _w in m.rows({}) if item.startswith("Micro")))
        m.record_audio(STEPS)
        rows = {item: (st, why) for item, st, why in m.rows(INV)}
        self.assertEqual(rows["Microphone present"][0], "VERIFIED")
        self.assertIn("audio check", rows["Microphone present"][1])
        self.assertEqual(rows["Speech recognition"], ("FAILED", rows["Speech recognition"][1]))
        self.assertEqual(rows["Speaker playback"][0], "UNCLEAR")
        self.assertEqual(rows["Speakers present"][0], "NOT CHECKED")
        self.assertEqual(rows["Bluetooth devices"][0], "DETECTED")                  # listed by Windows, never "verified"
        self.assertEqual(rows["Graphics (GPU)"][0], "DETECTED")
        self.assertIn("unproven", rows["Graphics (GPU)"][1])
        self.assertIn("2 of", m.describe(INV))

    def test_the_tool_and_phrases(self):
        app = self.make_app()
        self.assertIn("what's proven, not just present", app.registry.get("hardware.matrix").fn())
        for q in ("show me the hardware matrix", "what hardware is verified on my pc", "is my mic and speakers tested"):
            self.assertEqual(offline.intent(q), {"tool": "hardware.matrix", "args": {}}, q)
