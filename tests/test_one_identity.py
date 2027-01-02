"""Blueprint 1: one Pakman across chat, voice, the phone companion, Telegram and the local API. Every channel goes through
app.ask, so the model gets the same identity and rules whatever the source; only the channel note may differ. Scripted
model (MOCK) records the system prompt it was given."""
import re

from base import PMCase


class OneIdentity(PMCase):
    def prompts(self, source):
        app = self.make_app()
        b = self.script(app, [{"final": "Hello."}] * 4)
        app.ask("hi, who are you and what can you do for me today?", source=source)
        self.assertTrue(b.systems, f"no model call for source={source}")
        return b.systems[0]

    def test_same_identity_for_every_channel(self):
        base = self.prompts("user")
        name = re.search(r"\b(Pakman|PakMan)\b", base)
        self.assertIn("You run on their Windows PC", base)                 # never another OS, even in a dev container
        self.assertIsNotNone(name, "the main prompt doesn't name Pakman")
        core = base[:1500]
        for src in ("phone", "api", "voice"):
            other = self.prompts(src)
            self.assertIn(name.group(1), other, src)
            self.assertEqual(other[:1500], core, f"the identity/rules part differs for source={src}")
