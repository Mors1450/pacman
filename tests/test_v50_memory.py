import time
import unittest

from base import PMCase
from pacman_ai.core.memory import extract_preferences, similarity


class Sim(unittest.TestCase):
    def test_similarity_orders_sensibly(self):
        self.assertGreater(similarity("I drive a Ford truck", "which truck do I drive"), similarity("I drive a Ford truck", "my sister likes tea"))
        self.assertGreater(similarity("likes dark mode", "I like the dark modes"), 0.6)
        self.assertEqual(similarity("", "x"), 0.0)

    def test_preference_extraction(self):
        self.assertEqual(extract_preferences("I prefer dark mode in every app."), ["User likes dark mode in every app"])
        self.assertIn("User dislikes loud notifications", extract_preferences("honestly I hate loud notifications"))
        self.assertIn("User wants: never open chrome without asking", extract_preferences("Never open chrome without asking"))
        self.assertIn("User favourite colour is green", extract_preferences("my favourite colour is green"))
        for bad in ("do you like pizza?", "I like my password hunter2", "I love jane@example.com", "I like it", "x" * 500):
            self.assertEqual(extract_preferences(bad), [], bad)


class Store(PMCase):
    def test_duplicates_merge_and_gain_importance(self):
        m = self.make_app().memory
        a = m.add("User likes dark mode")
        b = m.add("user likes the dark mode")
        self.assertEqual(a, b)
        self.assertEqual(m.count(), 1)
        self.assertEqual(m.db.one("SELECT importance FROM memories WHERE id=?", (a,))["importance"], 2)
        c = m.add("User is allergic to peanuts")
        self.assertNotEqual(a, c)

    def test_correction_supersedes_old_fact(self):
        m = self.make_app().memory
        old = m.add("User lives in Chicago")
        new = m.add("Actually I moved: user lives in Boston")
        self.assertNotEqual(old, new)
        texts = [r["text"] for r in m.search("where does the user live", 5)]
        self.assertTrue(any("Boston" in t for t in texts))
        self.assertFalse(any("Chicago" in t for t in texts))
        self.assertEqual([h["id"] for h in m.history(new)], [new, old])      # history kept
        self.assertEqual(m.count(), 1)

    def test_explicit_correct_and_unknown_id(self):
        m = self.make_app().memory
        a = m.add("Birthday is March 3")
        b = m.correct(a, "Birthday is March 5")
        self.assertEqual([r["id"] for r in m.search("birthday")], [b])
        with self.assertRaises(ValueError):
            m.correct(9999, "x")

    def test_meaning_search_finds_without_shared_keywords(self):
        m = self.make_app().memory
        m.add("User drives a Ford truck")
        m.add("User's sister likes herbal tea")
        r = m.search("which trucks does the user drive", 3)
        self.assertIn("Ford truck", r[0]["text"])

    def test_expiry_and_prune(self):
        m = self.make_app().memory
        i = m.add("Dentist appointment Tuesday", expires_days=7)
        m.add("Likes jazz")
        self.assertEqual(len(m.search("dentist appointment")), 1)
        m.db.run("UPDATE memories SET expires=? WHERE id=?", (time.time() - 5, i))             # time passes
        self.assertEqual(m.search("dentist appointment"), [])
        res = m.prune()
        self.assertEqual(res["expired"], 1)
        self.assertIsNone(m.db.one("SELECT 1 x FROM memories WHERE id=?", (i,)))

    def test_recent_hides_expired_memories_before_prune(self):
        m = self.make_app().memory
        expired = m.add("Temporary hotel booking", expires_days=1)
        permanent = m.add("Prefers quiet hotels", kind="preference")
        m.db.run("UPDATE memories SET expires=? WHERE id=?", (time.time() - 1, expired))
        self.assertEqual([r["id"] for r in m.recent(10)], [permanent])
        self.assertEqual(m.recent(10, "fact"), [])

    def test_prune_removes_old_superseded_and_dangling_links(self):
        m = self.make_app().memory
        a = m.add("Lives in Chicago")
        b = m.add("Actually lives in Boston")
        m.db.run("UPDATE memories SET ts=? WHERE id=?", (time.time() - 40 * 86400, a))
        self.assertEqual(m.prune()["superseded"], 1)
        self.assertEqual(m.related(b), [])

    def test_links_and_expand(self):
        m = self.make_app().memory
        a = m.add("User plays guitar in a band")
        b = m.add("User's band rehearses on Thursday evenings")
        m.add("User dislikes spicy food")
        self.assertIn(b, [x["id"] for x in m.related(a)])
        self.assertTrue(m.related(b))
        got = m.search("guitar", 1, expand=True)
        self.assertEqual(len(got), 2)

    def test_usage_raises_rank(self):
        m = self.make_app().memory
        a = m.add("Tea with mint")
        b = m.add("Tea with milk")
        for _ in range(6):
            m.db.run("UPDATE memories SET uses=uses+1, last_used=? WHERE id=?", (time.time(), b))
        self.assertEqual(m.search("tea")[0]["id"], b)

    def test_old_unimportant_facts_fade_but_preferences_dont(self):
        m = self.make_app().memory
        fact = m.add("Coffee shop on 5th Avenue is nice")
        pref = m.add("Coffee should be black", kind="preference")
        year = time.time() - 700 * 86400
        m.db.run("UPDATE memories SET ts=? WHERE id IN (?,?)", (year, fact, pref))
        rows = {r["id"]: r for r in m.db.query("SELECT * FROM memories")}
        self.assertGreater(m._strength(rows[pref], time.time()), m._strength(rows[fact], time.time()))

    def test_search_survives_garbage_and_kind_filter(self):
        m = self.make_app().memory
        m.add("Prefers dark mode", kind="preference")
        m.add("Dark matter is interesting")
        self.assertEqual(m.search('"" ) OR (', 3) is not None, True)
        self.assertEqual({r["kind"] for r in m.search("dark", 5, kind="preference")}, {"preference"})
        self.assertEqual(m.search("", 3), [])

    def test_old_database_migrates(self):
        app = self.make_app()
        app.db.run("DROP TABLE memories_fts")
        app.db.script("DROP TRIGGER IF EXISTS mem_ai; DROP TRIGGER IF EXISTS mem_ad;")
        app.db.run("DROP TABLE memories")
        app.db.script("CREATE TABLE memories(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, text TEXT, tags TEXT DEFAULT '', importance INTEGER DEFAULT 1);")
        app.db.run("INSERT INTO memories(ts,kind,text) VALUES (1,'fact','old row')")
        from pacman_ai.core.memory import Memory
        m = Memory(app.db)
        self.assertEqual(m.count(), 1)
        self.assertTrue(m.add("new row") > 0)

    def test_embedder_blends_and_never_breaks_search(self):
        m = self.make_app().memory
        calls = []

        def emb(t):
            calls.append(t)
            return [1.0, 0.0] if "truck" in t or "vehicle" in t else [0.0, 1.0]
        m.embedder = emb
        a = m.add("User drives a truck")
        m.add("User likes tea")
        self.assertEqual(m.search("what vehicle", 1)[0]["id"], a)       # no shared words: found via embeddings
        m.embedder = lambda t: (_ for _ in ()).throw(RuntimeError("down"))
        self.assertTrue(m.search("truck"))                               # failing embedder: lexical still works
        m.embedder = emb
        m.db.run("DELETE FROM memory_vec")
        self.assertEqual(m.reindex(), 2)


class Wiring(PMCase):
    def test_episodes_similar(self):
        m = self.make_app().memory
        m.add_episode("user", "open my downloads folder", "Opened it", ["app.open"], True)
        m.add_episode("user", "what is the weather", "Sunny", [], True)
        m.add_episode("user", "open the downloads folder", "x", ["fs.list"], False)
        got = m.similar_episodes("please open my downloads folder now")
        self.assertEqual([g["tools"] for g in got], ["app.open"])        # only successful ones
        self.assertEqual(m.similar_episodes("open my downloads folder"), [])          # an identical prompt is skipped (no echo)

    def test_context_includes_memories_and_episodes_and_budget_drops_them(self):
        app = self.make_app()
        app.memory.add("User keeps tax papers in ~/Documents/taxes")
        app.memory.add_episode("user", "find my tax papers", "found", ["fs.search"], True)
        system, _ = app.context.build("where are my tax papers", [])
        self.assertIn("taxes", system)
        self.assertIn("SIMILAR PAST REQUESTS", system)
        app.cfg.set("brain.context_chars", 2500)
        system2, _ = app.context.build("where are my tax papers", [])
        self.assertNotIn("SIMILAR PAST REQUESTS", system2)

    def test_ask_learns_preferences_but_not_from_questions_or_talk_mode(self):
        app = self.make_app()
        self.script(app, [{"final": "ok"}] * 4)
        app.ask("I prefer short answers.")
        self.assertTrue(any("short answers" in r["text"] for r in app.memory.recent(5, "preference")))
        app.ask("do you like short answers?")
        self.assertEqual(len(app.memory.recent(5, "preference")), 1)
        app.cfg.set("learning.auto_preferences", False)
        app.ask("I hate pop-ups.")
        self.assertEqual(len(app.memory.recent(5, "preference")), 1)

    def test_tools(self):
        app = self.make_app()
        r = app.registry.call("memory.add", {"text": "Trip to Rome", "expires_days": "7"})
        self.assertTrue(r.ok)
        mid = int(r.output.split("#")[1].rstrip(")"))
        self.assertTrue(app.registry.call("memory.correct", {"id": str(mid), "text": "Trip to Madrid"}).ok)
        self.assertIn("Madrid", app.registry.call("memory.search", {"query": "trip"}).output)
        self.assertTrue(app.registry.call("memory.related", {"id": str(mid)}).ok)


if __name__ == "__main__":
    unittest.main()
