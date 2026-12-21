"""Everyday screen phrases reach the right UI Automation action (owner priority: autonomous desktop operation).
Measured before this fix: 'press the OK button' sent the keys the+OK+button; 'type hello into the search box' typed the whole
sentence; 'fill in the name field with John' wasn't understood. The real-window behaviour is in test_uia_act_win.py (Windows)."""
from base import PMCase
from pacman_ai.core import offline
from pacman_ai.winapp.uia_native import same_name_key


class ScreenPhrases(PMCase):
    def test_named_fields_are_filled_and_read_back(self):
        for q, field, value in (("type hello into the search box", "search", "hello"),
                                ("fill in the name field with John", "name", "John"),
                                ("set the email field to a@b.com", "email", "a@b.com"),
                                ("enter 'my notes' in the title field", "title", "my notes")):
            it = offline.intent(q)
            self.assertEqual(it["tool"], "ui.act", q)
            self.assertEqual({k: it["args"][k] for k in ("action", "name", "value", "expect_prop", "expect_equals")},
                             {"action": "set_value", "name": field, "value": value, "expect_prop": "value", "expect_equals": value}, q)

    def test_named_buttons_are_pressed_not_typed_as_keys(self):
        self.assertEqual(offline.intent("press the OK button")["args"], {"action": "invoke", "name": "OK", "role": "button"})
        self.assertEqual(offline.intent("press the remember me checkbox")["args"]["action"], "toggle")
        self.assertEqual(offline.intent("press ctrl c"), {"tool": "app.key", "args": {"combo": "ctrl+c"}})
        self.assertEqual(offline.intent("type hello world")["tool"], "app.type")

    def test_loose_names_are_still_equality(self):
        self.assertEqual(same_name_key("Name:"), same_name_key("name"))
        self.assertEqual(same_name_key("E-mail *"), same_name_key("e-mail"))
        self.assertNotEqual(same_name_key("Username"), same_name_key("name"))

    def test_select_all_then_copy_it_copies_the_selection(self):
        from pacman_ai.core import director
        app = self.make_app()
        steps = director.parser_plan("select all and copy it", offline.intent, app.registry)
        self.assertEqual([s["args"]["combo"] for s in steps], ["ctrl+a", "ctrl+c"])
        self.assertEqual(offline.intent("copy that")["tool"], "clipboard.copy_last")      # on its own it still means my last answer
        self.assertEqual(offline.intent("paste it here")["args"], {"combo": "ctrl+v"})
