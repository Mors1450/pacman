"""Blueprint 158: your own website rules for Pakman - a blocked list and an optional only-these-sites list - enforced at the
one URL check that page reads, redirects, Pakman's browser and 'open in your browser' all go through. No network needed:
the rules refuse before any connection (or DNS lookup) is made. 'Allowed' checks pass allow_private=True only to skip the
built-in DNS check, which needs a network."""
import unittest

from base import PMCase

from pacman_ai.computer import web
from pacman_ai.core import offline


class Rules(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def test_blocked_site_and_subdomains_refused_everywhere(self):
        self.app.cfg.set("web.blocked_domains", "Example.com, https://ads.test.net/x")
        for url in ("https://example.com/", "http://www.example.com/a", "https://deep.sub.example.com", "https://ads.test.net/"):
            with self.assertRaises(web.WebError) as e:
                web.check_url(url)
            self.assertIn("blocked by your website rules", str(e.exception))
        web.check_url("https://notexample.com/", allow_private=True)                      # a different site that merely ends the same way
        web.check_url("https://test.net/", allow_private=True)
        with self.assertRaises(web.WebError):
            web.fetch("https://example.com/page")                       # refused before any connection
        from pacman_ai.computer import browser
        with self.assertRaises(web.WebError):
            browser.open_url("https://www.example.com")

    def test_only_these_sites(self):
        self.app.cfg.set("web.only_domains", "wikipedia.org docs.python.org")
        web.check_url("https://en.wikipedia.org/wiki/X", allow_private=True)
        web.check_url("https://docs.python.org/3/", allow_private=True)
        with self.assertRaises(web.WebError) as e:
            web.check_url("https://python.org/")
        self.assertIn("isn't on your only-these-sites list", str(e.exception))
        self.app.cfg.set("web.blocked_domains", "en.wikipedia.org")      # blocked beats allowed
        with self.assertRaises(web.WebError):
            web.check_url("https://en.wikipedia.org/", allow_private=True)

    def test_redirect_to_a_blocked_site_is_refused(self):
        import urllib.request
        self.app.cfg.set("web.blocked_domains", "evil.test")
        h = web._Redirect()
        req = urllib.request.Request("https://fine.example.org/start")
        with self.assertRaises(web.WebError):
            h.redirect_request(req, None, 302, "Found", {}, "https://login.evil.test/")

    def test_no_rules_changes_nothing(self):
        web.check_url("https://example.com/", allow_private=True)
        with self.assertRaises(web.WebError):
            web.check_url("http://127.0.0.1/")                            # the built-in private-address block still applies

    def test_tools(self):
        reg = self.app.registry
        self.assertEqual(reg.get("sites.rules").risk, 0)
        self.assertEqual(reg.get("sites.block").risk, 1)                # tightening: no question
        self.assertEqual(reg.get("sites.unblock").risk, 3)              # loosening: asks
        out = reg.get("sites.block").fn("https://Reddit.com/r/x")
        self.assertIn("Blocked reddit.com", out)
        self.assertEqual(self.app.cfg.get("web.blocked_domains"), "reddit.com")
        reg.get("sites.block").fn("reddit.com")                         # twice: listed once
        self.assertEqual(self.app.cfg.get("web.blocked_domains"), "reddit.com")
        with self.assertRaises(web.WebError):
            web.check_url("https://old.reddit.com", allow_private=True)
        with self.assertRaises(ValueError):
            reg.get("sites.block").fn("a.com b.com")
        self.assertIn("isn't on your blocked list", reg.get("sites.unblock").fn("other.com"))
        self.assertIn("Unblocked reddit.com", reg.get("sites.unblock").fn("reddit.com"))
        web.check_url("https://old.reddit.com", allow_private=True)
        self.assertIn("Blocked sites: none", reg.get("sites.rules").fn())

    def test_settings_page_can_set_them(self):
        from pacman_ai.winapp import gui
        self.assertIn("web.blocked_domains", gui.SETTINGS)
        self.assertIn("web.only_domains", gui.SETTINGS)

    def test_routing(self):
        cases = {"block reddit.com for pakman": ("sites.block", {"domain": "reddit.com"}),
                 "never go to example.com": ("sites.block", {"domain": "example.com"}),
                 "unblock reddit.com for pakman": ("sites.unblock", {"domain": "reddit.com"}),
                 "what websites are blocked": ("sites.rules", {}),
                 "block youtube.com": ("admin.block_site", {"domain": "youtube.com"})}   # whole PC (hosts file) stays as it was
        for text, want in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), want, text)
        self.assertEqual(offline.intent("unblock notepad for pakman")["tool"], "control.allow_app")


class BrowserLanding(unittest.TestCase):
    """A click inside Pakman's browser that lands on a blocked site: the page is left at once. MOCK CDP session."""

    def test_click_landing_on_blocked_site_leaves_it(self):
        from pacman_ai.computer.autobrowser import BrowserError, Session as AutoBrowser
        b = AutoBrowser.__new__(AutoBrowser)
        sent = []
        b.cmd = lambda method, params=None: sent.append((method, params)) or {}
        old = web.rules_provider
        web.rules_provider = lambda: ("bad.test", "")
        try:
            b.url = "https://www.bad.test/landing"
            with self.assertRaises(BrowserError) as e:
                b._obey_site_rules()
            self.assertIn("that went to www.bad.test", str(e.exception))
            self.assertIn("I left the page", str(e.exception))
            self.assertEqual(sent, [("Page.navigate", {"url": "about:blank"})])
            self.assertEqual(b.url, "about:blank")
            b.url = "https://good.test/"
            b._obey_site_rules()
            self.assertEqual(len(sent), 1)
        finally:
            web.rules_provider = old


if __name__ == "__main__":
    unittest.main()
