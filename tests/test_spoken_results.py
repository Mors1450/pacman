"""What Pakman SAYS after doing something (owner priority 5): the check is reported ('checked it arrived'), not every window
title, read-back and path that the screen shows. Ordinary sentences keep their brackets."""
import unittest

from pacman_ai.interface.voice import clean_for_speech as say


class SpokenResults(unittest.TestCase):
    def test_transfer_reports_are_short_out_loud(self):
        t = ("Copied the order number 'ORD-1' from 'PM order page - Profile 1 - Microsoft\u200b Edge' (read from: \"Order number: ORD-1\") "
             "to Untitled. Checked: 'Untitled - Notepad' now shows it.")
        self.assertEqual(say(t), "Copied the order number 'ORD-1' from 'PM order page' to Untitled. Checked it arrived.")
        t = r"Copied the total '$4' from invoice.txt to C:\Users\me\Desktop\orders.txt. Checked: C:\Users\me\Desktop\orders.txt now contains it."
        self.assertEqual(say(t), "Copied the total '$4' from invoice.txt to orders.txt. Checked it arrived.")

    def test_typing_reports(self):
        t = "opened notepad first, typed 12 characters (into 'Untitled - Notepad', checked in front); afterwards 'Untitled - Notepad' is in front"
        self.assertEqual(say(t), "opened notepad first, typed 12 characters.")

    def test_ordinary_brackets_and_folders(self):
        self.assertEqual(say("The meeting (from 3pm) was moved."), "The meeting (from 3pm) was moved.")
        self.assertEqual(say(r"Saved it in C:\Users\me\Documents\."), "Saved it in Documents.")


if __name__ == "__main__":
    unittest.main()
