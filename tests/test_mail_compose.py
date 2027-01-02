"""'Write an email to Bob saying I'm late': a NEW draft from your words, opened in your mail app unsent (you press Send).
Real database and a real .eml file; the mail app is a FAKE os.startfile (labelled)."""
import email
import os
from pathlib import Path
from unittest import mock

from base import PMCase

from pacman_ai.core import offline


class Compose(PMCase):
    def test_contact_address_and_unknown(self):
        app = self.make_app()
        app.contacts.add("Bob Smith", email="bob@example.com")
        opened = []
        with mock.patch.object(os, "startfile", opened.append, create=True):
            out = app.registry.get("mail.compose").fn(to="bob", text="I'm running late. See you at 10.")
        self.assertIn("to bob@example.com (bob). NOT sent.", out)
        self.assertIn("press Send yourself", out)
        self.assertEqual(len(opened), 1)
        msg = email.message_from_bytes(Path(opened[0]).read_bytes())
        self.assertEqual((msg["To"], msg["Subject"], msg["X-Unsent"]), ("bob@example.com", "I'm running late", "1"))
        self.assertIn("See you at 10.", msg.get_payload())
        self.assertIn("NOT sent", app.registry.get("mail.compose").fn(to="sam@example.org", text="hi", open=False))
        self.assertIn("don't have an email address for carol", app.registry.get("mail.compose").fn(to="carol", text="hi"))
        with self.assertRaises(ValueError):
            app.mailtriage.compose("bob@example.com\nBcc: evil@x.com", "hi")         # no header injection
        self.assertEqual(app.registry.get("mail.compose").risk, 1)
        self.assertEqual(offline.intent("write an email to bob saying i'm late"),
                         {"tool": "mail.compose", "args": {"to": "bob", "text": "i'm late"}})
