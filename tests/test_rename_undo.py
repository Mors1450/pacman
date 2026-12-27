"""Blueprint 352: a bulk rename can be undone. The undo record is written before the first rename; a rename that fails
half-way puts the folder back; undo restores only files nothing has changed since. Real files in a temp folder."""
import os
from pathlib import Path

from base import PMCase

from pacman_ai.computer import extras
from pacman_ai.core import offline


class Undo(PMCase):
    def folder(self, names):
        d = Path(self.home) / "pics"
        d.mkdir()
        for n in names:
            (d / n).write_text(n, encoding="utf-8")
        return d

    def test_rename_then_undo(self):
        d = self.folder(["a.jpg", "b.jpg", "c.txt"])
        out = extras.bulk_rename(str(d), True, prefix="trip-", pattern="*.jpg")
        self.assertIn("Renamed 2 files (checked", out)
        self.assertEqual(sorted(os.listdir(d)), ["c.txt", "trip-a.jpg", "trip-b.jpg"])
        self.assertIn("Put back 2 of 2", extras.undo_rename())
        self.assertEqual(sorted(os.listdir(d)), ["a.jpg", "b.jpg", "c.txt"])
        self.assertEqual((d / "a.jpg").read_text(), "a.jpg")                 # the same file, not a new one
        self.assertEqual(extras.undo_rename(), "There's no bulk rename to undo.")

    def test_changed_files_are_left_alone(self):
        d = self.folder(["a.jpg", "b.jpg"])
        extras.bulk_rename(str(d), True, suffix="-x")
        (d / "a-x.jpg").rename(d / "mine.jpg")                                # you renamed one yourself
        (d / "b.jpg").write_text("new file", encoding="utf-8")                # and reused an old name
        out = extras.undo_rename()
        self.assertIn("Put back 0 of 2", out)
        self.assertIn("a-x.jpg (not there any more)", out)
        self.assertIn("b.jpg (that name is taken again)", out)
        self.assertEqual((d / "b.jpg").read_text(), "new file")              # never overwritten

    def test_failure_half_way_puts_everything_back(self):
        d = self.folder(["a.txt", "b.txt", "c.txt"])
        real = Path.rename
        calls = []

        def flaky(self, target):
            calls.append(self.name)
            if self.name == "b.txt":
                raise PermissionError("in use")
            return real(self, target)
        Path.rename = flaky
        try:
            out = extras.bulk_rename(str(d), True, prefix="z-")
        finally:
            Path.rename = real
        self.assertIn("Renaming stopped at b.txt", out)
        self.assertEqual(sorted(os.listdir(d)), ["a.txt", "b.txt", "c.txt"])
        self.assertEqual(extras.undo_rename(), "There's no bulk rename to undo.")

    def test_plan_only_writes_no_record_and_routing(self):
        d = self.folder(["a.txt"])
        self.assertIn("would be renamed", extras.bulk_rename(str(d), False, prefix="q-"))
        self.assertEqual(extras.undo_rename(), "There's no bulk rename to undo.")
        self.assertEqual(offline.intent("undo the rename"), {"tool": "fs.undo_rename", "args": {}})
        app = self.make_app()
        self.assertEqual(app.registry.get("fs.undo_rename").risk, 2)
