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

    def test_download_finishes_through_the_event_watcher_once(self):
        # the existing download watcher's event + a fire-once rule (no second download detector)
        dl = Path(self.home) / "dl"
        dl.mkdir()
        (dl / "big.iso.crdownload").write_text("...")
        sent = []
        self.app.notifier.send = lambda title, msg, urgency="normal", **k: sent.append(msg)
        with mock.patch.dict(paths._KNOWN_CACHE, {"downloads": str(dl)}):
            self.assertIn("big.iso finishes downloading", self.watch("download"))
        self.assertEqual(len(self.app.eventrules.list()), 1)
        for n in (1, 2):
            self.app.events.emit("download.finished", {"name": f"big{n}.iso", "path": str(dl / f"big{n}.iso")}, key=f"dl-{n}", source="test")
        for _ in range(60):
            if sent:
                break
            time.sleep(0.05)
        time.sleep(0.3)
        self.assertEqual(sent, ["Your download finished: big1.iso"])          # once, then the rule is gone
        self.assertEqual(self.app.eventrules.list(), [])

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


class CiWatch(PMCase):
    """'Tell me if my CI fails' (blueprint 180) uses the EXISTING GitHub Actions watcher + an event rule. Real event engine and
    rules; the CI event is emitted by the test (no GitHub call)."""

    def test_needs_a_watched_repo_then_notifies_through_the_real_rules(self):
        app = self.make_app()
        watch = app.registry.get("watch.when").fn
        self.assertIn("not watching any GitHub repository", watch("ci_failed"))
        app.cfg.set("events.github_repos", ["mors1450/pacman"])
        sent = []
        app.notifier.send = lambda title, msg, urgency="normal", **k: sent.append(msg)
        self.assertIn("fails in mors1450/pacman", watch("ci_failed"))
        app.events.emit("github.ci_failed", {"repo": "mors1450/pacman", "name": "Windows build", "branch": "main", "conclusion": "failure"},
                        key="test-run-1", source="test")
        import time
        for _ in range(50):
            if sent:
                break
            time.sleep(0.05)
        self.assertTrue(any("Windows build FAILED on main" in s for s in sent), sent)

    def test_routes(self):
        self.assertEqual(offline.intent("tell me if my ci fails")["args"], {"what": "ci_failed"})
        self.assertEqual(offline.intent("let me know when the build finishes")["args"], {"what": "ci_done"})
        self.assertEqual(offline.intent("watch mors1450/pacman on github"), {"tool": "github.watch", "args": {"repo": "mors1450/pacman"}})


class OnceRuleMigration(PMCase):
    def test_an_old_database_gets_the_once_column(self):
        from pacman_ai.automation.eventrules import EventRules
        app = self.make_app()
        app.db.script("DROP TABLE event_rules; CREATE TABLE event_rules(id INTEGER PRIMARY KEY, name TEXT, event TEXT, match TEXT, "
                      "action TEXT, payload TEXT, deliver TEXT DEFAULT 'auto', cooldown REAL DEFAULT 60, max_per_hour INTEGER DEFAULT 6, "
                      "enabled INTEGER DEFAULT 1, created REAL, runs INTEGER DEFAULT 0, last_run REAL DEFAULT 0);")
        rules = EventRules(app.db, app.cfg, app.events, notify=lambda *a: None)
        rid = rules.add("x", "download.finished", "notify", "done", once=True)
        self.assertEqual(rules.get(rid)["once"], 1)


class WhenIAmBack(PMCase):
    """Blueprint 484: an opt-in 'when I'm back' routine from keyboard/mouse idle time only (idle readings are a labelled FAKE)."""
    def test_fires_once_after_being_away_then_back(self):
        from pacman_ai.core import offline
        app = self.make_app()
        self.assertEqual(offline.intent("remind me about the laundry when i get back"),
                         {"tool": "watch.when", "args": {"what": "back", "target": "the laundry"}})
        out = app.registry.get("watch.when").fn("back", "the laundry")
        self.assertIn("after at least 10 minutes away", out)
        fired = []
        app.bus.subscribe(lambda ev: fired.append(ev) if ev.get("kind") == "trigger" else None)
        readings = iter([30, 700, 20])                                   # active, away 11+ min, back
        app.triggers.idle = lambda: next(readings)
        for _ in range(3):
            app.triggers.poll(None)
        self.assertEqual([e["detail"] for e in fired], ["you're back at your PC"])
        self.assertEqual([t for t in app.triggers.list() if t["kind"] == "user_returns"], [])        # once
