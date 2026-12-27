"""Blueprint 118: wake this PC from sleep at a set time. Parsing and messages with a MOCK PowerShell runner (labelled);
on Windows a real wake task is created in Task Scheduler's \\Pakman\\ folder, read back with WakeToRun on, then removed."""
import base64
import datetime as dt
import json
import os
import types
import unittest

from base import PMCase

from pacman_ai.core import offline
from pacman_ai.winapp import waketimer as W
from pacman_ai.winapp import winps

NOW = dt.datetime(2026, 12, 27, 22, 0)


class Parse(unittest.TestCase):
    def test_times(self):
        self.assertEqual(W.parse_when("7am", NOW), dt.datetime(2026, 12, 28, 7, 0))         # next 7am
        self.assertEqual(W.parse_when("23:30", NOW), dt.datetime(2026, 12, 27, 23, 30))    # later today
        self.assertEqual(W.parse_when("tomorrow at 6:30 am", NOW), dt.datetime(2026, 12, 28, 6, 30))
        self.assertEqual(W.parse_when("12am", NOW), dt.datetime(2026, 12, 28, 0, 0))
        self.assertEqual(W.parse_when("2026-12-30 07:05", NOW), dt.datetime(2026, 12, 30, 7, 5))
        for bad in ("soon", "25:00", "7:75", "2026-12-01 07:00", "2027-06-01 07:00"):
            with self.assertRaises(ValueError):
                W.parse_when(bad, NOW)


def runner(answers):
    seen = []

    def run(argv, **kw):                                   # MOCK PowerShell
        a = json.loads(base64.b64decode(kw["env"][winps.ENV]).decode("utf-8"))
        script = base64.b64decode(argv[argv.index("-EncodedCommand") + 1]).decode("utf-16-le")
        kind = ("create" if "Register-ScheduledTask" in script else "cancel" if "Unregister" in script
                else "timers" if "powercfg" in script else "list")
        seen.append((kind, a))
        return types.SimpleNamespace(stdout=json.dumps(answers.get(kind, {})), stderr="", returncode=0)
    return run, seen


class Messages(PMCase):
    def test_set_reads_back_and_warns_when_timers_are_off(self):
        run, seen = runner({"create": {"ok": True, "wake": True, "start": "2026-12-28T07:00:00"}, "timers": {"ac": 0, "dc": 0}})
        out = W.wake_at("7am", runner=run, now=NOW)
        self.assertIn("will wake from sleep at Monday 28 Dec, 07:00", out)
        self.assertIn("'Allow wake timers' is OFF", out)
        self.assertIn("can't wake a PC that is shut down", out)
        create = next(a for k, a in seen if k == "create")
        self.assertEqual(create, {"at": "2026-12-28T07:00", "name": "Pakman Wake 2026-12-28 0700", "folder": "\\Pakman\\"})

    def test_task_without_wake_is_reported_honestly(self):
        run, _ = runner({"create": {"ok": True, "wake": False}})
        self.assertIn("won't wake the PC", W.wake_at("7am", runner=run, now=NOW))

    def test_cancel_only_its_own_and_asks_which(self):
        two = {"list": {"tasks": [{"name": "Pakman Wake 2026-12-28 0700", "start": "x", "state": "Ready"},
                                  {"name": "Pakman Wake 2026-12-29 0700", "start": "y", "state": "Ready"}]}}
        run, seen = runner(two)
        self.assertIn("Which one?", W.cancel("", runner=run))
        run, seen = runner({**two, "cancel": {"ok": True}})
        self.assertIn("Removed the wake time 'Pakman Wake 2026-12-29 0700'", W.cancel("12-29", runner=run))
        self.assertTrue(all(a.get("folder") == "\\Pakman\\" for _k, a in seen if _k in ("list", "cancel")))

    def test_routing_and_risk(self):
        app = self.make_app()
        self.assertEqual(offline.intent("wake my pc at 7am"), {"tool": "power.wake_at", "args": {"time": "7am"}})
        self.assertEqual(offline.intent("cancel the wake timer")["tool"], "power.wake_cancel")
        self.assertEqual(app.registry.get("power.wake_at").risk, 3)          # asks first
        self.assertEqual(app.registry.get("power.wake_list").risk, 0)


@unittest.skipUnless(os.name == "nt", "real Task Scheduler")
class RealTask(unittest.TestCase):
    def test_create_read_back_and_remove(self):
        when = (dt.datetime.now() + dt.timedelta(days=2)).replace(hour=4, minute=17, second=0, microsecond=0)
        out = W.wake_at(when.strftime("%Y-%m-%d %H:%M"))
        self.assertIn("will wake from sleep", out, out)
        tasks = W.listing()
        mine = [t for t in tasks if t["name"] == "Pakman Wake " + when.strftime("%Y-%m-%d %H%M")]
        self.assertEqual(len(mine), 1, tasks)
        gone = W.cancel(when.strftime("%Y-%m-%d %H%M"))
        self.assertIn("checked: it's gone", gone)
        self.assertFalse([t for t in W.listing() if t["name"] == mine[0]["name"]])
        print(f"\nREAL WAKE TIMER: {out.split(' Note:')[0][:160]} -> removed")
