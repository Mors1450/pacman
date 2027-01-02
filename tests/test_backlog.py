"""Coding backlog (blueprint 194/195): priorities, acceptance criteria, dependencies; only approved items whose dependencies are
done get worked on; the worker records the code agent's real result. The model is SCRIPTED (labelled fake); the sandbox tests
are real."""
from pathlib import Path
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.core import specialists as SP
from pacman_ai.ext.registry import CallContext

GOOD = {"files": {"calc.py": "def add(a, b):\n    return a + b\n",
                  "tests/test_calc.py": "import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add\n"
                                        "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"}}


class BacklogTests(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.proj = Path(self.home) / "Documents" / "PakmanProjects" / "calc"
        self.proj.mkdir(parents=True)                              # found by computer/projects.py under Documents\PakmanProjects

    def call(self, name, args):
        return self.app.registry.call(name, args, CallContext(approver=AlwaysYes()))

    def test_order_dependencies_and_approval(self):
        b = self.app.backlog
        p = str(self.proj)
        a = b.add(p, "add function", "add(2,3) == 5", priority=2)
        c = b.add(p, "subtract function", priority=1, depends=[a])
        self.assertIsNone(b.next_ready())                           # nothing approved yet
        b.set_status(c, "approved")
        self.assertIsNone(b.next_ready())                           # approved but waits for #a
        self.assertIn(f"waits for #{a}", b.describe())
        b.set_status(a, "approved")
        self.assertEqual(b.next_ready()["id"], a)
        b.set_status(a, "done")
        self.assertEqual(b.next_ready()["id"], c)
        with self.assertRaises(ValueError):
            b.add(p, "x", depends=[999])

    def test_worker_builds_the_approved_item_and_records_the_result(self):
        b = self.app.backlog
        with mock.patch("pathlib.Path.home", return_value=Path(self.home)):
            r = self.call("backlog.add", {"title": "an add function", "project": "calc", "criteria": "add(2, 3) returns 5"})
        self.assertTrue(r.ok, r.output)
        n = int(r.output.split("#")[1].split(":")[0])
        self.assertEqual(b.get(n)["status"], "proposed")
        self.assertEqual(Path(b.get(n)["project"]), self.proj.resolve())
        self.assertIn("Nothing is ready", self.call("backlog.work", {}).output)
        b.set_status(n, "approved")
        seen = self.script(self.app, [GOOD]).seen
        r = self.call("backlog.work", {})
        self.assertTrue(r.ok, r.output)
        self.assertIn(f"Backlog #{n} (an add function): done - tests pass", r.output)
        self.assertIn("Acceptance criteria (the tests must check these): add(2, 3) returns 5", seen[0])
        self.assertEqual(b.get(n)["status"], "done")
        self.assertTrue((self.proj / "calc.py").exists())

    def test_approval_belongs_to_the_user(self):
        asked = []

        class Recorder:                                             # records the approval prompt, then says no
            def request(self, *a, **k):
                asked.append(a)
                return False
        n = self.app.backlog.add(str(self.proj), "x")
        r = self.app.registry.call("backlog.approve", {"id": str(n)}, CallContext(approver=Recorder()))
        self.assertTrue(asked)
        self.assertFalse(r.ok)
        self.assertEqual(self.app.backlog.get(n)["status"], "proposed")
        for sp in SP.SPECIALISTS.values():
            self.assertFalse(sp.allows("backlog.approve"), sp.id)

    def test_phrases(self):
        cases = {"add a dark mode toggle to the backlog for my site project": ("backlog.add", {"title": "a dark mode toggle", "project": "site"}),
                 "show me the backlog": ("backlog.list", {}), "what's next in the backlog": ("backlog.list", {}),
                 "approve backlog item 3": ("backlog.approve", {"id": "3"}), "work on the backlog": ("backlog.work", {}),
                 "drop backlog item 2": ("backlog.drop", {"id": "2"})}
        for q, (tool, args) in cases.items():
            self.assertEqual(offline.intent(q), {"tool": tool, "args": args}, q)
