"""Blueprint 325: notes can be pinned to the top of the list and of search results; older databases get the column in place."""
from base import PMCase

from pacman_ai.core import offline


class Pins(PMCase):
    def test_pin_moves_to_top_and_unpin(self):
        app = self.make_app()
        n = app.notes
        n.add("buy milk", "milk")
        n.add("call the dentist", "dentist")
        n.add("renew passport", "passport")
        self.assertTrue(n.list().splitlines()[0].startswith("#3"))          # newest first
        self.assertIn("Pinned note #1: milk", n.pin(1))
        first = n.list().splitlines()[0]
        self.assertTrue(first.startswith("📌 #1") and "milk" in first, first)
        n.add("milk the cow is a joke", "joke")
        self.assertTrue(n.search("milk").startswith("#1"))                     # pinned first in search too
        self.assertIn("Unpinned note #1", n.pin(1, False))
        self.assertFalse(n.list().startswith("📌"))
        with self.assertRaises(ValueError):
            n.pin(99)

    def test_tool_and_routing(self):
        app = self.make_app()
        app.notes.add("x", "x")
        self.assertIn("Pinned note #1", app.registry.get("note.pin").fn("1"))
        self.assertIn("Unpinned", app.registry.get("note.pin").fn("1", "false"))
        self.assertEqual(offline.intent("unpin note 4"), {"tool": "note.pin", "args": {"id": "4", "on": False}})

    def test_old_database_is_migrated(self):
        app = self.make_app()
        app.notes.add("kept", "kept")
        app.db.run("ALTER TABLE notes DROP COLUMN pinned")                    # what a database from before looks like
        from pacman_ai.intel.notes import Notes
        n = Notes(app.db)
        self.assertIn("pinned", {r["name"] for r in app.db.query("PRAGMA table_info(notes)")})
        self.assertIn("kept", n.list())                                       # existing notes untouched
        Notes(app.db)                                                          # running again changes nothing
