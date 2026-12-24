"""Taskbar and tray (blueprint 105). Item listing and click selection on a labelled FAKE UIA answer; CI-Windows reads the real
taskbar of the runner's desktop session (if Windows gives it one) and reports honestly when there is none."""
import os
import unittest

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.winapp import shelltray as T

FAKE = {"elements": [
    {"name": "Start", "type": "Button", "aid": "StartButton"},
    {"name": "Discord - 1 running window", "type": "Button", "aid": ""},
    {"name": "Discord", "type": "Button", "aid": "tray1"},
    {"name": "Show Hidden Icons", "type": "Button", "aid": "SystemTrayIcon"},
    {"name": "Network Internet access", "type": "Button", "aid": ""},
    {"name": "", "type": "Button", "aid": "x"},
    {"name": "Clock", "type": "Text", "aid": "clock"}]}


class Shell(PMCase):
    def test_items_and_click_choose_exactly_one(self):
        found = T.items(elements_fn=lambda h: FAKE, windows=[("taskbar", 10)])
        names = [i["name"] for i in found]
        self.assertEqual(names, ["Start", "Discord - 1 running window", "Discord", "Show Hidden Icons", "Network Internet access"])
        self.assertIn("Hidden tray icons only show up", T.describe(found))
        acted = []
        out = T.click("discord", found, act=lambda a, sel, h: acted.append((a, sel, h)))       # FAKE uia.act: records
        self.assertEqual(acted, [("invoke", {"aid": "tray1"}, 10)])                          # the exact name wins
        self.assertIn("Clicked 'Discord' on the taskbar", out)
        with self.assertRaises(Exception) as e:
            T.click("network", [dict(found[4]), dict(found[4], name="Network Wi-Fi", aid="n2")], act=lambda *a: self.fail("guessed"))
        self.assertIn("Which one", str(e.exception))
        with self.assertRaises(LookupError):
            T.click("spotify", found, act=lambda *a: self.fail("clicked nothing-match"))

    def test_phrases(self):
        self.assertEqual(offline.intent("what's on my taskbar"), {"tool": "taskbar.items", "args": {}})
        self.assertEqual(offline.intent("click the discord icon in the system tray"), {"tool": "taskbar.click", "args": {"name": "discord"}})
        self.assertEqual(offline.intent("click show hidden icons"), {"tool": "taskbar.click", "args": {"name": "Show hidden icons"}})


@unittest.skipUnless(os.name == "nt", "the real shell taskbar")
class RealTaskbar(PMCase):
    def test_reads_the_real_taskbar_or_says_there_is_none(self):
        wins = T.shell_windows()
        out = T.describe(T.items())
        if not wins:
            self.assertIn("can't see the taskbar", out)
        else:
            self.assertTrue(out.startswith(("Taskbar", "Second taskbar", "Tray overflow", "I can't see")), out)
