"""Talking to Pakman the way people talk (owner priority 5): hesitations and a polite wrapper around the command - 'um, could
you open notepad please', 'would you mind opening calculator' - reach the same instant action as the bare command. Statements
about YOU ('I want to sleep') are never turned into commands, and a rule written for the polite words still wins."""
import unittest

from pacman_ai.core import offline


class Spoken(unittest.TestCase):
    def route(self, q):
        r = offline.intent(q)
        return r and r.get("tool"), r and r.get("args")

    def test_polite_and_hesitant_requests_reach_the_action(self):
        cases = {
            "um can you type hello in notepad": ("app.type", {"text": "hello", "app": "notepad"}),
            "could you please open notepad": ("app.open", {"name": "notepad"}),
            "hey can you uh close spotify": ("app.close_all", {"app": "spotify"}),
            "pakman would you mind opening calculator": ("app.open", {"name": "calculator"}),
            "so like whats on my screen": ("eyes.explain", {}),
            "can you click save": ("ui.click", {"name": "save"}),
            "um what time is it in tokyo": ("system.time", {"place": "tokyo"}),
            "could you lock my pc": ("system.lock", {}),
            "can you open my downloads folder for me please": ("app.open_path", {"path": "downloads"}),
            "can you uh copy the order number from the order page into notepad please":
                ("xfer.copy", {"source": "window:order page", "what": "order number", "dest": "window:notepad"}),
        }
        for q, want in cases.items():
            with self.subTest(q=q):
                self.assertEqual(self.route(q), want)

    def test_app_names_as_speech_writes_them(self):
        self.assertEqual(self.route("open note pad"), ("app.open", {"name": "notepad"}))
        self.assertEqual(self.route("type hello in note pad"), ("app.type", {"text": "hello", "app": "notepad"}))
        self.assertEqual(self.route("close note pad"), ("app.close_all", {"app": "notepad"}))
        self.assertEqual(self.route("open power point"), ("app.open", {"name": "powerpoint"}))
        self.assertEqual(self.route("open spot if i")[1]["service"], "spotify")
        self.assertEqual(self.route("open notepad++"), ("app.open", {"name": "notepad++"}))

    def test_what_you_say_about_yourself_stays_yours(self):
        for q in ("i want to sleep", "i need to rest", "can you sleep", "i want to shut down for the night"):
            with self.subTest(q=q):
                self.assertNotIn(self.route(q)[0], ("system.sleep", "system.shutdown", "power.sleep", "system.lock"))

    def test_multiline_and_odd_spacing_never_loop(self):
        # was: a prompt with a newline never compared equal after clean-up, so intent() recursed until the stack ran out
        offline.intent("Translate to spanish:\n<text>\nWhere is the station?\n</text>")
        offline.intent("um\n\tplease \n can you")
        self.assertEqual(offline.intent("could you\nopen notepad")["tool"], "app.open")

    def test_depolite_keeps_the_command(self):
        d = offline.depolite
        self.assertEqual(d("Um, could you possibly open Notepad, please?"), "open Notepad")
        self.assertEqual(d("okay so uh would you mind closing chrome for me"), "close chrome")
        self.assertEqual(d("I want you to play some jazz"), "play some jazz")
        self.assertEqual(d("I want to sleep"), "I want to sleep")

    def test_the_director_plans_a_spoken_two_step_request(self):
        from base import PMCase
        from pacman_ai.core import director

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        try:
            steps = director.parser_plan("okay so um open notepad and then type hello there", offline.intent, c.make_app().registry)
        finally:
            c.tearDown()
        self.assertEqual([s["tool"] for s in steps], ["app.open", "app.type"])
        self.assertEqual(steps[1]["args"]["text"], "hello there")


if __name__ == "__main__":
    unittest.main()
