import unittest
from pathlib import Path
from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext


class Notes(PMCase):
    def test_note_lifecycle(self):
        app = self.make_app()
        r = app.notes.add("Buy milk and read chapter 4", tags="todo")
        self.assertIn("#1", r)
        self.assertTrue(list((Path(app.notes.db.path).parent / "notes").glob("0001-*.md")))
        app.notes.append(1, "also call dad")
        self.assertIn("call dad", app.notes.show(1))
        self.assertIn("milk", app.notes.search("chapter"))
        self.assertIn("Buy milk", app.notes.list())
        self.assertIn("deleted", app.notes.delete(1))
        self.assertIn("No notes", app.notes.list())
        with self.assertRaises(ValueError):
            app.notes.add("  ")


class Browse(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.opened = []
        import pacman_ai.computer.browser as b
        self._orig = b.open_url
        b.open_url = lambda u: self.opened.append(u) or "opened"
        self.addCleanup(setattr, b, "open_url", self._orig)
        import pacman_ai.computer.web as w
        self._s = w.search
        w.search = lambda q, cfg, vault=None, n=8: [
            {"title": "A", "url": "https://a.example.org/x", "snippet": "s"}, {"title": "local", "url": "http://127.0.0.1/admin", "snippet": ""},
            {"title": "B", "url": "https://b.example.org/y", "snippet": "s"}, {"title": "file", "url": "file:///etc/passwd", "snippet": ""},
            {"title": "C", "url": "https://c.example.org/z", "snippet": "s"}]
        self.addCleanup(setattr, w, "search", self._s)
        self._ip = w.is_public_host
        w.is_public_host = lambda h: not h.startswith("127.")
        self.addCleanup(setattr, w, "is_public_host", self._ip)

    def call(self, tool, args):
        return self.app.registry.call(tool, args, CallContext(approver=AlwaysYes()))

    def test_google(self):
        r = self.call("browser.google", {"query": "rust lifetimes & borrowing"})
        self.assertTrue(r.ok, r.output)
        self.assertEqual(self.opened, ["https://www.google.com/search?q=rust+lifetimes+%26+borrowing"])

    def test_pullup_opens_only_public_https_and_caps(self):
        r = self.call("browser.pullup", {"query": "x", "count": "2"})
        self.assertTrue(r.ok, r.output)
        self.assertEqual(self.opened, ["https://a.example.org/x", "https://b.example.org/y"])
        self.opened.clear()
        self.call("browser.pullup", {"query": "x", "count": "99"})
        self.assertEqual(len(self.opened), 3)               # only 3 safe results existed, never local/file URLs

    def test_pullup_opens_the_one_best_page_with_a_short_reply(self):
        import pacman_ai.computer.web as w
        w.search = lambda *a, **k: [
            {"title": "Best Buy Canada", "url": "https://www.bestbuy.ca/en-ca", "snippet": ""},
            {"title": "Electric Bikes | Best Buy", "url": "https://www.bestbuy.ca/en-ca/category/electric-bikes/1234", "snippet": ""},
            {"title": "Other", "url": "https://c.example.org/z", "snippet": ""}]
        r = self.call("browser.pullup", {"query": "electric bikes at best buy"})
        self.assertEqual(self.opened, ["https://www.bestbuy.ca/en-ca/category/electric-bikes/1234"])   # not the home page, not 3 tabs
        self.assertEqual(r.output.strip(), "Opened Electric Bikes | Best Buy (bestbuy.ca).")
        self.assertNotIn("https://", r.output)

    def test_pullup_falls_back_to_google(self):
        import pacman_ai.computer.web as w
        w.search = lambda *a, **k: []
        self.call("browser.pullup", {"query": "zzz"})
        self.assertIn("google.com/search", self.opened[0])

    def test_research_notes(self):
        app = self.app
        app.research.gather = lambda t, d="normal": [{"n": 1, "title": "T", "url": "https://a.example.org/x", "score": 80, "host": "a.example.org", "text": "x" * 300}]
        app.research.synthesize = lambda t, s: ("## Summary\nFacts [1].", "test")
        r = self.call("research.notes", {"topic": "black holes", "open_sources": "true"})
        self.assertTrue(r.ok, r.output)
        self.assertIn("Saved note", r.output)
        self.assertIn("https://a.example.org/x", app.notes.show(1))
        self.assertEqual(self.opened, ["https://a.example.org/x"])

    def test_intents(self):
        from pacman_ai.core import offline
        i = offline.intent
        self.assertEqual(i("google rust lifetimes"), {"tool": "browser.google", "args": {"query": "rust lifetimes"}, "say": "Opening Google"})
        self.assertEqual(i("pull up info on black holes")["tool"], "browser.pullup")
        self.assertEqual(i("research black holes and take notes")["args"]["topic"], "black holes")
        self.assertEqual(i("take notes on the french revolution")["tool"], "research.notes")
        self.assertEqual(i("take a note: call mom at 5")["tool"], "note.add")
        self.assertEqual(i("show my notes")["tool"], "note.list")
        self.assertEqual(i("find notes about physics")["tool"], "note.search")
        self.assertEqual(i("research quantum computing")["tool"], "research.run")


if __name__ == "__main__":
    unittest.main()
