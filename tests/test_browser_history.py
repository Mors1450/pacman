"""Opt-in browser history (blueprint 156) on REAL SQLite files in the Chromium and Firefox layouts (test data, labelled):
off by default, on only from the user's own words, and a search only on the user's own request."""
import os
import sqlite3
import time
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.computer import browserhistory as H
from pacman_ai.core import offline, orchestrator


def said(text):
    return mock.patch.object(orchestrator, "_TURN", (text, "user", time.time()))


class History(PMCase):
    def make(self, now):
        local, roaming = Path(self.home) / "Local", Path(self.home) / "Roaming"
        edge = local / "Microsoft" / "Edge" / "User Data" / "Default"
        edge.mkdir(parents=True)
        con = sqlite3.connect(edge / "History")
        con.execute("CREATE TABLE urls(id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_time INTEGER)")
        chromium = lambda t: int((t + H.CHROMIUM_EPOCH) * 1_000_000)   # noqa: E731
        con.executemany("INSERT INTO urls(url,title,last_visit_time) VALUES (?,?,?)", [
            ("https://example.org/rust-borrow-checker?token=abc", "Understanding the Rust borrow checker", chromium(now - 3600)),
            ("https://news.example.com/x", "Weather tomorrow", chromium(now - 7200)),
            ("https://old.example.net/rust", "Rust from long ago", chromium(now - 40 * 86400))])
        con.commit()
        con.close()
        ff = roaming / "Mozilla" / "Firefox" / "Profiles" / "abc.default"
        ff.mkdir(parents=True)
        con = sqlite3.connect(ff / "places.sqlite")
        con.execute("CREATE TABLE moz_places(id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_date INTEGER)")
        con.execute("INSERT INTO moz_places(url,title,last_visit_date) VALUES (?,?,?)",
                    ("https://docs.example.com/rust-lifetimes", "Rust lifetimes explained", int((now - 1800) * 1_000_000)))
        con.commit()
        con.close()
        return H.sources(str(local), str(roaming))

    def test_search_reads_copies_and_shows_no_full_urls(self):
        now = time.time()
        srcs = self.make(now)
        self.assertEqual([lab for lab, _p in srcs], ["Edge", "Firefox"])
        out = H.search("rust", 7, 10, srcs, now)
        self.assertIn("Rust lifetimes explained  (docs.example.com)  [Firefox]", out)
        self.assertIn("Understanding the Rust borrow checker  (example.org)  [Edge]", out)
        self.assertNotIn("long ago", out)                                  # outside the 7 days
        self.assertNotIn("token=abc", out)                                 # never the full URL with its query
        self.assertLess(out.index("lifetimes"), out.index("borrow"))       # newest first

    def test_off_by_default_on_only_from_the_users_words(self):
        app = self.make_app()
        hist, access = app.registry.get("browser.history").fn, app.registry.get("browser.history_access").fn
        with said("what was that rust page i looked at"):
            self.assertIn("is off", hist("rust"))
        with said("summarise this page"):                                  # a model / page asking to turn it on
            self.assertIn("only turn on", access("true"))
        self.assertFalse(app.cfg.get("browser.history_access"))
        with said("let pakman read my browser history"):
            access("true")
        self.assertTrue(app.cfg.get("browser.history_access"))
        with said("open notepad"), self.assertRaises(PermissionError):    # on, but nobody asked for a history search
            hist("rust")
        with said("stop reading my browser history"):
            access("false")
        self.assertFalse(app.cfg.get("browser.history_access"))

    def test_phrases(self):
        cases = {"let pakman read my browser history": ("browser.history_access", {"on": "true"}),
                 "stop reading my browser history": ("browser.history_access", {"on": "false"}),
                 "search my browser history for rust": ("browser.history", {"query": "rust"}),
                 "what was that page about rust lifetimes i looked at yesterday": ("browser.history", {"query": "rust lifetimes", "days": "2"})}
        for q, (tool, args) in cases.items():
            self.assertEqual(offline.intent(q), {"tool": tool, "args": args}, q)
