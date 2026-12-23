"""'Monitor this task and notify me when it finishes' (owner's vision list): one-shot watches. Real trigger engine, database,
audit and tool; the process list, battery sample and clock-free folder states are labelled test inputs."""
import os
import time
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai import paths
from pacman_ai.core import offline


class WatchWhen(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.fired = []
        self.app.triggers.dispatch = lambda action, payload, detail, t: self.fired.append((action, payload))
        self.eng = self.app.triggers
        self.watch = self.app.registry.get("watch.when").fn

    def test_app_closed_fires_once_after_it_was_seen_running(self):
        procs = {"notepad.exe", "explorer.exe"}
        self.eng.processes = lambda: set(procs)                        # test input: the running process list
        out = self.watch("app_closed", "notepad")
        self.assertIn("I'll tell you when notepad closes", out)
        self.eng.poll(None)
        self.assertEqual(self.fired, [])                                  # still running
        procs.discard("notepad.exe")
        self.eng.poll(None)
        self.assertEqual(self.fired, [("notify", "notepad closed.")])
        self.assertEqual(self.eng.list(), [])                            # one-shot: removed after firing
        self.eng.poll(None)
        self.assertEqual(len(self.fired), 1)

    def test_an_app_that_isnt_running_is_said_plainly(self):
        self.eng.processes = lambda: {"explorer.exe"}
        self.assertIn("isn't running", self.watch("app_closed", "spotify"))
        self.assertEqual(self.eng.list(), [])

    def test_download_finishes(self):
        dl = Path(self.home) / "dl"
        dl.mkdir()
        (dl / "big.iso.crdownload").write_text("...")
        with mock.patch.dict(paths._KNOWN_CACHE, {"downloads": str(dl)}):
            self.assertIn("big.iso finishes downloading", self.watch("download"))
        self.eng.poll(None)
        self.assertEqual(self.fired, [])
        (dl / "big.iso.crdownload").rename(dl / "big.iso")
        self.eng.poll(None)
        self.assertEqual(self.fired, [("notify", "Your download finished: download finished: big.iso")])

    def test_battery_and_cpu(self):
        self.watch("battery_full", "80")
        self.watch("cpu_normal")
        self.eng.poll({"cpu": 90, "mem_pct": 10, "disk_pct": 10, "battery": {"percent": 79, "status": "charging"}})
        self.assertEqual(self.fired, [])
        self.eng.poll({"cpu": 90, "mem_pct": 10, "disk_pct": 10, "battery": {"percent": 80, "status": "charging"}})
        self.assertEqual(self.fired, [("notify", "Battery: battery at 80%.")])
        st = self.eng._state
        self.eng.poll({"cpu": 5, "mem_pct": 10, "disk_pct": 10, "battery": None})
        for k in st.values():                                             # pretend the 30 s have passed
            if "since" in k:
                k["since"] -= 31
        self.eng.poll({"cpu": 5, "mem_pct": 10, "disk_pct": 10, "battery": None})
        self.assertEqual(self.fired[-1], ("notify", "Your PC has calmed down: cpu back to 5%."))

    def test_storage_low_warns_at_most_daily(self):
        self.watch("storage_low")
        full = {"cpu": 5, "mem_pct": 10, "disk_pct": 95, "battery": None}
        self.eng.poll(full)
        self.eng.poll(full)
        self.assertEqual(len(self.fired), 1)                              # cooldown: not every 5 seconds
        self.assertEqual(len(self.eng.list()), 1)                          # ongoing, not removed
        self.assertEqual(offline.intent("warn me when my storage is low")["args"], {"what": "storage_low"})

    def test_file_appears(self):
        target = Path(self.home) / "report.pdf"
        self.watch("file", str(target))
        self.eng.poll(None)
        self.assertEqual(self.fired, [])
        target.write_text("x")
        self.eng.poll(None)
        self.assertEqual(len(self.fired), 1)

    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("tell me when my download finishes"), {"tool": "watch.when", "args": {"what": "download"}})
        self.assertEqual(i("let me know when chrome closes")["args"], {"what": "app_closed", "target": "chrome"})
        self.assertEqual(i("tell me when my battery reaches 80%")["args"], {"what": "battery_full", "target": "80"})
        self.assertEqual(i("warn me if my battery gets low")["args"], {"what": "battery_low"})
        r = self.app.registry.get("watch.when").risk
        self.assertEqual(r({})[0] if callable(r) else r, 1)                            # notify-only: nothing is run
