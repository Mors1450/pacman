"""A model's plan that writes YOUR named file as a bare name is pointed at the folder YOUR request named (measured: qwen2.5:7b,
CI run 52945030892, the real-model file mission saved to the wrong place). Unit test; the folder check is patched so the
Windows-style paths in the request exist."""
import unittest
from unittest import mock
from pacman_ai.core import director

FOLDER = r"C:\Users\me\AppData\Local\Temp\pakman-mission-x"
REQ = (f"Use Notepad to create a text file named pakman-note-1.txt inside {FOLDER}. Put exactly this text in it: hello. "
       "Save the file, then open that folder in File Explorer.")


def bind(steps, req=REQ, exists=(FOLDER,)):
    with mock.patch.object(director, "_is_dir", lambda p: p in exists):
        return director._bind_folder(steps, req)


class BindFolder(unittest.TestCase):
    def test_bare_name_goes_to_the_named_folder(self):
        out = bind([{"tool": "fs.write", "args": {"path": "pakman-note-1.txt", "content": "hello"}}])
        self.assertEqual(out[0]["args"]["path"], FOLDER + r"\pakman-note-1.txt")

    def test_model_path_with_a_folder_is_never_changed(self):
        out = bind([{"tool": "fs.write", "args": {"path": r"D:\Other\pakman-note-1.txt", "content": "x"}}])
        self.assertEqual(out[0]["args"]["path"], r"D:\Other\pakman-note-1.txt")

    def test_name_the_user_never_said_is_left(self):
        out = bind([{"tool": "fs.write", "args": {"path": "made-up.txt", "content": "x"}}])
        self.assertEqual(out[0]["args"]["path"], "made-up.txt")

    def test_folder_that_does_not_exist_is_ignored(self):
        out = bind([{"tool": "fs.write", "args": {"path": "pakman-note-1.txt", "content": "x"}}], exists=())
        self.assertEqual(out[0]["args"]["path"], "pakman-note-1.txt")

    def test_two_folders_named_is_ambiguous(self):
        req = REQ + r" Also copy it to C:\Backup later."
        out = bind([{"tool": "fs.write", "args": {"path": "pakman-note-1.txt", "content": "x"}}], req=req, exists=(FOLDER, r"C:\Backup"))
        self.assertEqual(out[0]["args"]["path"], "pakman-note-1.txt")

    def test_only_file_writing_tools(self):
        out = bind([{"tool": "app.open", "args": {"name": "pakman-note-1.txt"}}, {"tool": "fs.read", "args": {"path": "pakman-note-1.txt"}}])
        self.assertEqual(out[1]["args"]["path"], "pakman-note-1.txt")
        self.assertNotIn("path", out[0]["args"])


if __name__ == "__main__":
    unittest.main()


from base import PMCase  # noqa: E402
import json  # noqa: E402


class InventedToolRepair(PMCase):
    """MOCK scripted model replies: the repair round is TOLD the real tools of that family, and nothing is auto-substituted."""

    def test_repair_round_lists_the_real_tools(self):
        app = self.make_app()
        seen = []
        bad = json.dumps({"steps": [{"role": "windows_operator", "tool": "fs.new", "args": {"path": "a.txt"}}]})
        real = app.router.complete

        def fake(messages, system="", **k):
            seen.append(messages[-1]["content"] if messages else "")
            return type("C", (), {"text": bad, "backend": "scripted"})()
        app.router.complete = fake
        try:
            steps, problem = director.model_plan("make a file a.txt", app.router, app.registry)
        finally:
            app.router.complete = real
        self.assertIsNone(steps)                                  # still refused: an invented tool is never swapped for a real one
        self.assertIn("fs.write", problem)
        self.assertTrue(len(seen) == 2 and "fs.write" in seen[1])  # the correction the model got named the real tool
