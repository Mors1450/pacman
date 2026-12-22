"""Tools that used to fail with 'which one?' now carry the options, so a mission ASKS (needs_answer) instead of failing.
Real displays.resolve, contacts store and registry; the display list is labelled test data (no real monitors needed)."""
from base import PMCase
from pacman_ai.winapp import displays


def _d(n, name, primary=False):
    return {"number": n, "name": name, "device": f"\\\\.\\DISPLAY{n}", "primary": primary, "width": 1920, "height": 1080, "hz": 60,
            "orientation": "landscape", "x": 0, "y": 0, "scale": 100}


class WhichOne(PMCase):
    def test_two_secondary_displays_carry_the_choice(self):
        ds = [_d(1, "Laptop", True), _d(2, "Dell U2720Q"), _d(3, "LG 27GL850")]
        with self.assertRaises(RuntimeError) as e:
            displays.resolve(ds, "secondary")
        c = e.exception.choice
        self.assertEqual((c["arg"], c["options"]), ("display", ["2", "3"]))
        self.assertEqual(displays.resolve(ds, c["options"][1])["name"], "LG 27GL850")      # the answer resolves to exactly one

    def test_an_ambiguous_contact_carries_the_choice_and_the_send_still_asks(self):
        app = self.make_app()
        app.messenger.contacts.add("Sam Lee", email="sam.lee@example.com")
        app.messenger.contacts.add("Sam Park", email="sam.park@example.com")
        r = app.registry.call("message.send", {"to": "Sam", "text": "running late"})
        self.assertFalse(r.ok)
        if r.data:                                     # reached the tool: the options ride along for a mission to ask
            self.assertEqual((r.data["arg"], sorted(r.data["options"])), ("to", ["Sam Lee", "Sam Park"]))
        else:                                          # or the Guardian stopped it first (sending always asks): nothing was sent
            self.assertTrue(r.denied)

    def test_selftest_gives_no_linux_advice(self):
        import inspect
        from pacman_ai import selftest
        self.assertNotIn("chmod", inspect.getsource(selftest))
