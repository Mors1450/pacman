"""'Undo that' reverses the LAST thing Pakman changed - found in the audit log, reversed by the tool that really does it,
and said plainly when it can't be. Real files and the real registry (Guardian judges the undo at its own risk)."""
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import undolast
from pacman_ai.ext.registry import CallContext


class Yes:
    def request(self, req):
        return True


def entry(kind, ts, **data):
    return {"kind": kind, "ts": ts, "data": data}


class Pure(unittest.TestCase):
    def test_the_newest_successful_change_wins(self):
        now = 1000.0
        log = [entry("tool_call", 900, tool="fs.delete", args={"path": "C:/x/a.txt"}), entry("tool_result", 901, tool="fs.delete", ok=True),
               entry("tool_call", 950, tool="system.theme", args={"mode": "dark"}), entry("tool_result", 951, tool="system.theme", ok=False),
               entry("tool_call", 960, tool="fs.read", args={"path": "b"}), entry("tool_result", 961, tool="fs.read", ok=True)]
        last, rev = undolast.plan(log, now)
        self.assertEqual(last["tool"], "fs.delete")                   # a failed change and a read are skipped
        self.assertEqual(rev, ("fs.restore", {"name": "a.txt"}))
        self.assertEqual(undolast.plan(log, now + 3600), (None, None))  # too long ago: nothing
        log.append({"kind": "undone", "ts": 970, "data": {"tool": "fs.delete", "ts": 900}})
        self.assertEqual(undolast.plan(log, now), (None, None))       # already undone: not again

    def test_reverses(self):
        r = undolast.reverse_of
        self.assertEqual(r("system.theme", {"mode": "dark"}), ("system.theme", {"mode": "light"}))
        self.assertEqual(r("app.type", {"text": "x", "app": "notepad"}), ("app.key", {"combo": "ctrl+z", "window": "notepad"}))
        self.assertEqual(r("xfer.copy", {"dest": "window:notepad"}), ("app.key", {"combo": "ctrl+z", "window": "notepad"}))
        self.assertEqual(r("fs.bulk_rename", {}), ("fs.undo_rename", {}))
        self.assertIsNone(r("message.send", {"to": "bob"}))            # a sent message can't be unsent: never faked
        self.assertIsNone(r("system.power", {"action": "shutdown"}))

    def test_typing_is_undone_only_while_it_is_still_the_latest_edit(self):
        log = [entry("tool_call", 100, tool="app.type", args={"text": "x", "app": "notepad"}), entry("tool_result", 101, tool="app.type", ok=True)]
        self.assertEqual(undolast.plan(log, 150)[1], ("app.key", {"combo": "ctrl+z", "window": "notepad"}))
        self.assertIsNone(undolast.plan(log, 400)[1])                 # minutes later Ctrl+Z might undo YOUR typing


class ThroughTheRegistry(PMCase):
    def setUp(self):
        super().setUp()
        self.h = Path(self.home) / "u"
        (self.h / "Documents").mkdir(parents=True)
        from pacman_ai import paths
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.h), "USERPROFILE": str(self.h)}),
                  mock.patch.object(paths, "known_folder", lambda n: self.h / n.capitalize())):
            p.start()
            self.addCleanup(p.stop)
        self.app = self.make_app()

    def call(self, name, args=None):
        return self.app.registry.call(name, args or {}, CallContext(approver=Yes()))

    def test_delete_then_undo_that_brings_it_back(self):
        f = self.h / "Documents" / "plan.txt"
        f.write_text("my plan", encoding="utf-8")
        self.assertTrue(self.call("fs.delete", {"path": str(f)}).ok)
        self.assertFalse(f.exists())
        level, why = self.app.registry.get("undo.last").risk({})
        self.assertGreaterEqual(level, 1)
        self.assertIn("fs.restore", why)                                # the approval says what will really happen
        res = self.call("undo.last")
        self.assertTrue(res.ok, res.output)
        self.assertEqual(f.read_text(encoding="utf-8"), "my plan")        # checked on disk, not by the message
        self.assertIn("Undid the last change (fs.delete)", res.output)
        again = self.call("undo.last")                                   # nothing else to undo: said, nothing done
        self.assertIn("nothing I changed", again.output)

    def test_something_that_cant_be_undone_is_said_plainly(self):
        self.app.audit.log("tool_call", tool="message.send", args={"to": "bob"})
        self.app.audit.log("tool_result", tool="message.send", ok=True)
        res = self.call("undo.last")
        self.assertIn("can't undo that automatically - nothing was changed now", res.output)
        self.assertEqual(self.app.registry.get("undo.last").risk({})[0], 0)


if __name__ == "__main__":
    unittest.main()
