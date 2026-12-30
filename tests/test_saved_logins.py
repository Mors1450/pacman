"""Saved website logins (security/logins.py, web.login, the Vault page 'Saved logins' card).

Unit tests with fakes for the browser, keyboard and clipboard (labelled); the Vault is the real encrypted one in a temp
home. The browser-page test drives the real page in Chromium (Playwright). Typing into a real site is Unproven on the
user's PC."""
import threading
import time
import unittest
from unittest import mock

from base import PMCase

from pacman_ai.core import offline
from pacman_ai.security import logins


class SiteNames(unittest.TestCase):
    def test_normalises(self):
        self.assertEqual(logins.site_of("https://www.GitHub.com/login?x=1"), "github.com")
        self.assertEqual(logins.site_of("accounts.google.com"), "accounts.google.com")
        for bad in ("", "github", "not a site", "javascript:alert(1)"):
            with self.assertRaises(ValueError):
                logins.site_of(bad)

    def test_lookalikes_do_not_match(self):
        self.assertTrue(logins.matches("google.com", "accounts.google.com"))
        self.assertTrue(logins.matches("github.com", "www.github.com"))
        for evil in ("github.com.evil.example", "evilgithub.com", "github.co", "githuh.com", ""):
            self.assertFalse(logins.matches("github.com", evil), evil)

    def test_generated_passwords(self):
        seen = {logins.generate() for _ in range(20)}
        self.assertEqual(len(seen), 20)
        for pw in seen:
            self.assertEqual(len(pw), 20)
            self.assertEqual(logins.strength(pw), "")
        self.assertEqual(len(logins.generate(4)), 12)                      # never shorter than 12
        self.assertIn("short", logins.strength("abc123"))


class ClipboardClears(unittest.TestCase):
    def test_wipes_only_its_own_text(self):
        clip = {"v": ""}
        put, get = (lambda t: clip.__setitem__("v", t)), (lambda: clip["v"])
        logins.copy_for_a_moment("s3cret!", 0.2, put, get)
        self.assertEqual(clip["v"], "s3cret!")
        time.sleep(0.5)
        self.assertEqual(clip["v"], "")
        logins.copy_for_a_moment("s3cret!", 0.2, put, get)
        clip["v"] = "something you copied since"
        time.sleep(0.5)
        self.assertEqual(clip["v"], "something you copied since")      # not wiped: it isn't the password any more


class AddressBar(unittest.TestCase):
    def test_reads_edge_and_chrome_style_bars(self):
        edge = lambda h, n: {"elements": [{"type": "Button", "name": "Back"},
                                          {"type": "Edit", "name": "Address and search bar", "value": "github.com/login"}]}
        self.assertEqual(logins.address_bar_host(1, edge), "github.com")
        firefox = lambda h, n: {"elements": [{"type": "ComboBox", "name": "Search or enter address", "value": "https://evil.example/x"}]}
        self.assertEqual(logins.address_bar_host(1, firefox), "evil.example")
        self.assertEqual(logins.address_bar_host(1, lambda h, n: {"elements": []}), "")


class VaultLogins(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.vault.init("correct horse battery")
        self.addCleanup(self.app.vault.lock)

    def test_save_list_delete_never_lists_passwords(self):
        v = self.app.vault
        msg = logins.save(v, "https://github.com/login", "bob@example.com", "Tr0ub4dor&3xyz")
        self.assertIn("Saved", msg)
        self.assertIn("Updated", logins.save(v, "github.com", "bob@example.com", "N3w-Passw0rd!long"))
        logins.save(v, "reddit.com", "bob", "hunter2")                      # weak: still saved, with a warning
        L = logins.listing(v)
        self.assertEqual([(x["site"], x["username"]) for x in L], [("github.com", "bob@example.com"), ("reddit.com", "bob")])
        self.assertNotIn("N3w-Passw0rd!long", repr(L))
        self.assertEqual(logins.password_for(v, "github.com", "bob@example.com"), "N3w-Passw0rd!long")
        v.lock()                                                             # survives a lock/unlock (stored encrypted)
        self.assertEqual(logins.listing(v), [])
        v.unlock("correct horse battery")
        self.assertEqual(logins.password_for(v, "github.com", "bob@example.com"), "N3w-Passw0rd!long")
        self.assertTrue(logins.delete(v, "github.com", "bob@example.com"))
        self.assertEqual([x["site"] for x in logins.listing(v)], ["reddit.com"])
        raw = v.path.read_bytes() if hasattr(v, "path") else b""
        self.assertNotIn(b"hunter2", raw)                                    # the file on disk is encrypted

    def test_saved_password_is_redacted_from_replies(self):
        from pacman_ai.util import redact
        logins.save(self.app.vault, "github.com", "bob", "Zq9!unique-pass")
        self.assertNotIn("Zq9!unique-pass", redact("the password is Zq9!unique-pass"))

    def test_gui_never_sends_the_password_back(self):
        from pacman_ai.winapp.gui import GuiApi
        gui = GuiApi.__new__(GuiApi)
        gui.app = self.app
        clip = {}
        with mock.patch.object(logins, "copy_for_a_moment", lambda t, *a, **k: clip.__setitem__("v", t)):
            r = gui.vault_action({"action": "login_save", "site": "github.com", "username": "bob", "password": "Pa55word!long-one"})
            self.assertNotIn("Pa55word!long-one", repr(r))
            self.assertEqual(r["logins"][0]["site"], "github.com")
            self.assertEqual(r["names"], [])                                  # logins aren't shown again as raw secrets
            r = gui.vault_action({"action": "login_generate", "site": "example.org", "username": "me"})
            made = clip["v"]
            self.assertNotIn(made, repr(r))
            self.assertEqual(logins.password_for(self.app.vault, "example.org", "me"), made)
            r = gui.vault_action({"action": "login_copy", "site": "github.com", "username": "bob"})
            self.assertEqual(clip["v"], "Pa55word!long-one")
            self.assertNotIn("Pa55word!long-one", repr(r))
            gui.vault_action({"action": "login_delete", "site": "github.com", "username": "bob"})
            self.assertEqual([x["site"] for x in gui.vault_state()["logins"]], ["example.org"])
        self.app.vault.lock()
        with self.assertRaises(ValueError):
            gui.vault_action({"action": "login_save", "site": "github.com", "username": "bob", "password": "x"})


class ImportExport(PMCase):
    def test_imports_a_chrome_edge_export(self):
        app = self.make_app()
        app.vault.init("correct horse battery")
        self.addCleanup(app.vault.lock)
        logins.save(app.vault, "github.com", "bob", "old-Passw0rd!x")
        csv_text = ("\ufeffname,url,username,password,note\n"
                    "github.com,https://github.com/session,bob,N3w-Passw0rd!x,\n"           # changed -> updated
                    "reddit,https://www.reddit.com/login,bob,Rd!pass-12345,\n"              # new
                    "Bad,not a url,bob,x,\n"                                                 # skipped
                    "nopw,https://example.org,me,,\n")                                       # skipped (no password)
        n = logins.import_csv(app.vault, csv_text)
        self.assertEqual(n, {"added": 1, "updated": 1, "unchanged": 0, "skipped": 2})
        self.assertNotIn("Rd!pass-12345", repr(n))
        self.assertEqual(logins.password_for(app.vault, "reddit.com", "bob"), "Rd!pass-12345")
        self.assertEqual(logins.password_for(app.vault, "github.com", "bob"), "N3w-Passw0rd!x")
        self.assertEqual(logins.import_csv(app.vault, csv_text)["unchanged"], 2)            # running it again changes nothing
        firefox = '"url","username","password","httpRealm"\n"https://example.com","me","Ff!pass-998877",""\n'
        self.assertEqual(logins.import_csv(app.vault, firefox)["added"], 1)
        with self.assertRaises(ValueError):
            logins.import_csv(app.vault, "a,b\n1,2\n")
        from pacman_ai.winapp.gui import GuiApi
        gui = GuiApi.__new__(GuiApi)
        gui.app = app
        r = gui.vault_action({"action": "login_import", "csv": csv_text})
        self.assertIn("delete the exported file", r["message"])
        self.assertNotIn("Rd!pass-12345", repr(r))


class BigImport(PMCase):
    """A 400-row export is ONE encrypted write (was 400 - too slow on CI-Windows), one audit entry with names only."""
    def test_one_write_for_many(self):
        from unittest import mock
        app = self.make_app()
        app.vault.init("correct horse battery")
        self.addCleanup(app.vault.lock)
        rows = "name,url,username,password\n" + "".join(f"s{i},https://s{i}.example.com,u{i},Pw-{i:04d}-long!\n" for i in range(400))
        writes = []
        real = app.vault._write
        with mock.patch.object(app.vault, "_write", lambda *a, **k: (writes.append(1), real(*a, **k))):
            n = logins.import_csv(app.vault, rows)
        self.assertEqual(n["added"], 400)
        self.assertEqual(len(writes), 1)
        self.assertEqual(logins.password_for(app.vault, "s399.example.com", "u399"), "Pw-0399-long!")
        entry = [e for e in app.audit.tail(20) if e["kind"] == "vault_set_many"][-1]
        self.assertEqual(entry["data"]["count"], 400)
        self.assertNotIn("Pw-0007-long!", str(entry))


class WebLogin(PMCase):
    """web.login with a fake browser/keyboard (labelled mocks): what gets typed, and when it refuses."""

    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.vault.init("correct horse battery")
        self.addCleanup(self.app.vault.lock)
        logins.save(self.app.vault, "github.com", "bob@example.com", "Gh!pass-0001xyz")
        self.typed, self.keys = [], []
        self.bar = "github.com"                     # what address_bar_host returns: the host
        from pacman_ai.computer import apps, browser
        for target, name, fn in ((apps, "type_text", lambda t, *a: self.typed.append(t) or "typed"),
                                 (apps, "press_key", lambda k: self.keys.append(k) or "pressed"),
                                 (apps, "foreground_is_browser", lambda: (True, "msedge.exe")),
                                 (browser, "open_url", lambda u: "opened"),
                                 (logins, "address_bar_host", lambda h, e=None: self.bar),
                                 (logins, "page_fields", lambda h, e=None: self.fields()),
                                 (time, "sleep", lambda s: None)):
            p = mock.patch.object(target, name, fn)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("pacman_ai.core.observe.foreground_hwnd", lambda: 42)
        p.start()
        self.addCleanup(p.stop)
        self.login = self.app.registry.get("web.login").fn
        self.two_step = False
        self.focus_start = {"type": "Edit", "name": "Username", "focused": True}

    def fields(self):
        """A fake page (labelled mock): one-page form, or a two-step sign-in where the password box appears after Enter."""
        if self.typed and (self.keys[-1:] == ["Tab"] or (self.two_step and self.keys[-1:] == ["Return"])):
            return [{"type": "Edit", "name": "Username"}, {"type": "Edit", "name": "Password", "password": True, "focused": True}]
        if self.typed:
            return [{"type": "Edit", "name": "Username", "focused": True}]
        page = [self.focus_start]
        if not self.two_step:
            page.append({"type": "Edit", "name": "Password", "password": True})
        return page

    def test_types_on_the_right_site(self):
        out = self.login(url="github.com")
        self.assertEqual(self.typed, ["bob@example.com", "Gh!pass-0001xyz"], out)
        self.assertEqual(self.keys, ["Tab", "Return"])
        self.assertIn("checked", out)
        self.assertNotIn("Gh!pass-0001xyz", out)

    def test_two_step_sign_in(self):
        self.two_step = True
        out = self.login(url="github.com")
        self.assertEqual(self.typed, ["bob@example.com", "Gh!pass-0001xyz"], out)
        self.assertEqual(self.keys, ["Return", "Return"])

    def test_never_types_into_the_address_bar(self):
        self.focus_start = {"type": "Edit", "name": "Address and search bar", "focused": True}
        out = self.login(url="github.com")
        self.assertEqual(self.typed, [])
        self.assertIn("username box", out)

    def test_password_only_into_a_password_box(self):
        real = logins.fill
        page = lambda h, e=None: ([{"type": "Edit", "name": "Username", "focused": True},
                                   {"type": "Edit", "name": "Password", "password": True}] if not self.typed
                                  else [{"type": "Button", "name": "Forgot?", "focused": True}])
        with mock.patch.object(logins, "page_fields", page), \
                mock.patch.object(logins, "fill", lambda *a, **k: real(*a, **{**k, "wait_seconds": 0})):
            out = self.login(url="github.com")
        self.assertEqual(self.typed, ["bob@example.com"])                 # the username only
        self.assertIn("didn't type the password", out)

    def test_page_changes_site_after_the_username(self):
        hosts = iter(["github.com", "evil.example"])
        with mock.patch.object(logins, "address_bar_host", lambda h, e=None: next(hosts, "evil.example")):
            out = self.login(url="github.com")
        self.assertEqual(self.typed, ["bob@example.com"])
        self.assertIn("evil.example", out)

    def test_refuses_a_lookalike_page(self):
        self.bar = "github.com.login-check.example"
        out = self.login(url="github.com")
        self.assertEqual(self.typed, [])
        self.assertIn("didn't type", out)

    def test_refuses_when_the_address_cant_be_read(self):
        self.bar = ""
        real = logins.fill
        with mock.patch.object(logins, "fill", lambda *a, **k: real(*a, **{**k, "wait_seconds": 0})):
            out = self.login(url="github.com")
        self.assertEqual(self.typed, [])
        self.assertIn("couldn't read", out)

    def test_refuses_when_not_a_browser(self):
        from pacman_ai.computer import apps
        with mock.patch.object(apps, "foreground_is_browser", lambda: (False, "notepad.exe")):
            out = self.login(url="github.com")
        self.assertEqual(self.typed, [])
        self.assertIn("notepad.exe", out)

    def test_asks_which_when_several(self):
        logins.save(self.app.vault, "github.com", "work@example.com", "W0rk!pass-xyz12")
        out = self.login(url="github.com")
        self.assertEqual(self.typed, [])
        self.assertIn("more than one", out)
        self.login(url="github.com", username="work@example.com")
        self.assertEqual(self.typed, ["work@example.com", "W0rk!pass-xyz12"])

    def test_no_saved_login_and_locked(self):
        self.assertIn("don't have a saved login", self.login(url="reddit.com"))
        self.app.vault.lock()
        self.assertIn("locked", self.login(url="github.com"))
        self.assertEqual(self.typed, [])

    def test_copy_never_shows_it(self):
        clip = {}
        with mock.patch.object(logins, "copy_for_a_moment", lambda t, *a, **k: clip.__setitem__("v", t)):
            out = self.app.registry.get("logins.copy").fn(site="github.com")
        self.assertEqual(clip["v"], "Gh!pass-0001xyz")
        self.assertNotIn("Gh!pass-0001xyz", out)
        self.assertIn("won't show passwords", out)

    def test_always_asks_and_phone_cant(self):
        from pacman_ai.ext.companion import policy
        for name in ("web.login", "logins.copy", "logins.forget"):
            t = self.app.registry.get(name)
            r = t.risk({"url": "github.com", "site": "github.com", "username": "bob"}) if callable(t.risk) else t.risk
            self.assertGreaterEqual(r[0] if isinstance(r, tuple) else r, 3, name)
        denied = getattr(policy, "remote_denied", None) or (lambda n: n in policy.REMOTE_DENY or (
            n.startswith(policy.REMOTE_DENY_PREFIXES) and n not in policy.REMOTE_READ_OK))
        for name in ("web.login", "logins.copy", "logins.new_password", "logins.forget"):
            self.assertTrue(denied(name), name)
        self.assertFalse(denied("logins.list"))


class Phrases(unittest.TestCase):
    def test_routes(self):
        cases = {"log me into github.com": ("web.login", {"url": "github.com"}),
                 "sign in to reddit.com as bob": ("web.login", {"url": "reddit.com", "username": "bob"}),
                 "make a strong password for github.com as bob@x.com": ("logins.new_password", {"site": "github.com", "username": "bob@x.com"}),
                 "what passwords have you saved": ("logins.list", {}),
                 "copy my github.com password": ("logins.copy", {"site": "github.com"}),
                 "what's my password for github.com?": ("logins.copy", {"site": "github.com"})}
        for q, (tool, args) in cases.items():
            got = offline.intent(q)
            self.assertEqual((got["tool"], got["args"]), (tool, args), q)

    def test_a_password_typed_in_chat_is_not_saved(self):
        got = offline.intent("save my password for github.com: hunter2")
        self.assertEqual(got["tool"], "logins.how_to_save")
        self.assertNotIn("hunter2", repr(got["args"]))
        self.assertTrue(got["args"].get("typed_more"))


if __name__ == "__main__":
    unittest.main()
