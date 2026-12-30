"""'Take a screenshot and copy it': the picture is put on the clipboard and CHECKED (size read back). Fake PowerShell runs here
(labelled); the real clipboard is tests/test_clipimage_win.py (CI-Windows)."""
import unittest
from types import SimpleNamespace

from pacman_ai.core import offline
from pacman_ai.winapp import clipimage


class ClipImage(unittest.TestCase):
    def test_checked_or_failed(self):
        ok = lambda *a, **k: SimpleNamespace(stdout='{"ok":true,"w":1920,"h":1080,"want_w":1920,"want_h":1080}', stderr="")   # noqa: E731
        self.assertIn("1920x1080 picture is on it", clipimage.copy_image("C:/x.png", run=ok))
        bad = lambda *a, **k: SimpleNamespace(stdout='{"ok":false}', stderr="")   # noqa: E731
        with self.assertRaises(RuntimeError):
            clipimage.copy_image("C:/x.png", run=bad)
        seen = {}

        def spy(cmd, **k):
            seen["cmd"] = cmd
            return SimpleNamespace(stdout='{"ok":true,"w":1,"h":1,"want_w":1,"want_h":1}', stderr="")
        clipimage.copy_image("C:/it's; rm -rf.png", run=spy)
        self.assertIn("-STA", seen["cmd"])
        self.assertNotIn("rm -rf", " ".join(seen["cmd"]))                 # the path travels encoded, never as script text

    def test_phrases(self):
        self.assertEqual(offline.intent("take a screenshot and copy it to the clipboard")["args"], {"copy": "true"})
        self.assertEqual(offline.intent("take a screenshot")["args"], {})


if __name__ == "__main__":
    unittest.main()
