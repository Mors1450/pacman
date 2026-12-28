"""The bug report bundle never contains a secret (blueprint 385): every key/token format Pakman knows, a Vault value, a
saved-login password and a password inside a web address are planted in the crash log, the audit log and the mistakes
log; the bundle must hold none of them. Real files; no network."""
import unittest
from unittest import mock

from base import PMCase

from pacman_ai import selftest, util

SAMPLES = {
    "anthropic": "sk-ant-" + "a1B2" * 8, "openai project": "sk-proj-" + "Ab3_xY-9" * 6, "openai legacy": "sk-" + "a1b2" * 8,
    "openrouter": "sk-or-v1-" + "a1" * 20, "google": "AIza" + "B7" * 17 + "c", "xai": "xai-" + "Q" * 30, "groq": "gsk_" + "z" * 30,
    "hugging face": "hf_" + "k" * 34, "github": "ghp_" + "G" * 36, "github fine-grained": "github_pat_" + "A1_" * 15,
    "aws": "AKIA" + "ABCDEFGHIJKLMNOP", "slack": "xoxb-" + "1234-abcd" * 3, "stripe": "sk_live_" + "x" * 24,
    "telegram": "123456789:AA" + "h" * 33, "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk_LMNOP",
    "bearer": "Bearer abcdefghijklmnopqrstuvwxyz0123", "url password": "https://bob:Hunter2Secret@example.com/x",
    "private key": "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
}


class BugReport(PMCase):
    def test_no_secret_survives(self):
        app = self.make_app()
        app.vault.init("correct horse battery")
        self.addCleanup(app.vault.lock)
        app.vault.set("weird-token", "Zz9!not-a-known-format-77")              # any shape: redacted by its exact value
        from pacman_ai.security import logins
        logins.save(app.vault, "github.com", "bob", "Gh!saved-login-pass-01")
        planted = list(SAMPLES.values()) + ["Zz9!not-a-known-format-77", "Gh!saved-login-pass-01"]
        import pathlib
        import tempfile
        crash = pathlib.Path(tempfile.mkdtemp()) / "crash.log"
        crash.write_text("Traceback ...\n" + "\n".join(f"value={v}" for v in planted), encoding="utf-8")
        for v in planted:
            app.audit.log("probe", note=f"saw {v}")
        with mock.patch.object(selftest, "crash_log", lambda: crash), \
                mock.patch.object(selftest, "run", lambda *a, **k: []), mock.patch.object(selftest, "render", lambda r: "(self-test skipped here)"), \
                mock.patch.object(app.mistakes, "report", lambda: "mistake: " + " ".join(planted)):
            out = selftest.bugreport(app, str(pathlib.Path(tempfile.mkdtemp()) / "bug.txt"))
        text = pathlib.Path(out).read_text(encoding="utf-8")
        leaked = [k for k, v in list(SAMPLES.items()) + [("vault value", planted[-2]), ("saved login", planted[-1])]
                  if (v.split()[-1] if k != "url password" else "Hunter2Secret") in text]
        self.assertEqual(leaked, [], "secrets left in the bug report")
        self.assertIn("[REDACTED]", text)
        self.assertNotIn("XDG_SESSION", text)

    def test_every_form_is_named_not_shown(self):
        for k, v in SAMPLES.items():
            self.assertTrue(util.secret_kinds(v), k)
        for ordinary in ("https://example.com/a:b", "12:30", "sk-short", "the bearer of good news", "eyJ is not a token"):
            self.assertEqual(util.secret_kinds(ordinary), [], ordinary)


if __name__ == "__main__":
    unittest.main()
