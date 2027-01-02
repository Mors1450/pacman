"""Private journal (blueprint 613): only the user's own words go in, it is read only on the user's own request, and no
specialist can touch it. Real store; the user's turn is recorded as the chat would."""
import time
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai.core import offline, orchestrator
from pacman_ai.core import specialists as SP
from pacman_ai.ext.registry import CallContext


def said(text):
    return mock.patch.object(orchestrator, "_TURN", (text, "user", time.time()))


class Journal(PMCase):
    def test_own_words_in_own_request_out(self):
        app = self.make_app()
        add, read = app.registry.get("journal.add").fn, app.registry.get("journal.read").fn
        with said("journal: today the robot finally walked"):
            self.assertIn("Saved to your journal", add("today the robot finally walked"))
        with said("summarise this page"), self.assertRaises(PermissionError):
            add("I hate my job")                                     # a model's or page's words: refused
        with said("open notepad"), self.assertRaises(PermissionError):
            read()                                                   # nobody asked for the journal
        with said("read my journal"):
            self.assertIn("today the robot finally walked", read())
        self.assertIn("reflection question", app.registry.get("journal.prompt").fn())
        r = app.registry.call("journal.delete", {"id": "1"}, CallContext(approver=AlwaysYes()))
        self.assertIn("Deleted journal entry #1", r.output)
        for sp in SP.SPECIALISTS.values():
            self.assertFalse(sp.allows("journal.read") or sp.allows("journal.add"), sp.id)

    def test_phrases(self):
        self.assertEqual(offline.intent("journal: had a great day at school"), {"tool": "journal.add", "args": {"text": "had a great day at school"}})
        self.assertEqual(offline.intent("read my journal"), {"tool": "journal.read", "args": {}})
        self.assertEqual(offline.intent("give me a journal prompt"), {"tool": "journal.prompt", "args": {}})


class StaysPrivate(PMCase):
    def test_journal_words_are_not_remembered_or_traced(self):
        app = self.make_app()
        out = app.ask("journal: secret-word-xyzzy happened today and I live in Xyzzyville now").answer
        self.assertIn("Saved to your journal", out)
        eps = app.db.query("SELECT * FROM episodes")
        self.assertFalse(any("xyzzy" in str(dict(e)) for e in eps))
        traces = app.db.query("SELECT * FROM traces") if app.db.one("SELECT name FROM sqlite_master WHERE name='traces'") else []
        self.assertFalse(any("xyzzy" in str(dict(t)).lower() for t in traces))
        self.assertFalse([m for m in app.memory.search("Xyzzyville", 5) if "xyzzy" in m["text"].lower()])   # not "noticed" either
