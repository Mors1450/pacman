"""Save As / Open dialogs (blueprint 108): every outcome is reported honestly; a 'replace?' question is never answered for you.
On Windows CI a real Notepad Save As dialog is filled and the file is checked on disk."""
import os
import subprocess
import tempfile
import time
import unittest

from pacman_ai.winapp import filedialog as F


class Explain(unittest.TestCase):
    P = r"C:\Users\me\Documents\notes.txt"

    def test_not_a_dialog(self):
        self.assertIn("isn't a Save/Open dialog", F.explain({"cls": "Notepad", "title": "Untitled"}, self.P, "save", None, None))

    def test_followup_question_is_left_to_you(self):
        out = F.explain({"cls": "#32770", "found": True, "typed": self.P, "followup": "Confirm Save As",
                         "followup_text": "notes.txt already exists. Do you want to replace it?"}, self.P, "save", None, None)
        self.assertIn("I stopped there", out)
        self.assertIn("already exists", out)

    def test_saved_is_checked_on_disk(self):
        r = {"cls": "#32770", "found": True, "typed": self.P, "closed": True, "button": "Save"}
        self.assertIn("checked on disk", F.explain(r, self.P, "save", None, lambda: (True, 5.0, 12)))
        self.assertIn("was not created", F.explain(r, self.P, "save", None, lambda: (False, 0.0, 0)))
        self.assertIn("did not change", F.explain(r, self.P, "save", (True, 5.0, 12), lambda: (True, 5.0, 12)))

    def test_paths(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(F.check_path(os.path.join(d, "a.txt"), "save"), os.path.join(d, "a.txt"))
            with self.assertRaises(ValueError):
                F.check_path(os.path.join(d, "missing", "a.txt"), "save")
            with self.assertRaises(ValueError):
                F.check_path(os.path.join(d, "a.txt"), "open")


class FailuresAreErrors(unittest.TestCase):
    """dialog.file never reports success for something that didn't happen: no dialog / not saved -> the tool fails."""
    def test_no_dialog_raises(self):
        from pacman_ai.winapp import filedialog as F
        import tempfile, os as _os
        target = _os.path.join(tempfile.mkdtemp(), "x.txt")
        with self.assertRaises(RuntimeError) as e:
            F.fill(target, "save", runner=lambda *a, **k: __import__("types").SimpleNamespace(   # MOCK PowerShell runner
                stdout='{"cls": "Notepad", "title": "Untitled - Notepad"}', stderr="", returncode=0))
        self.assertIn("isn't a Save/Open dialog", str(e.exception))


class OpenUsesItsOwnBox(unittest.TestCase):
    """The Open dialog's File name box is AutomationId 1148; 1001 there is a different box (CI-Windows run 51925537858:
    filling 1001 and pressing Open left the dialog open). The mode reaches the script, which tries the right id first."""
    def test_mode_reaches_the_script_and_ids_are_ordered(self):
        import base64
        import json
        from pacman_ai.winapp import filedialog as F
        from pacman_ai.winapp import winps
        self.assertIn("if ([string]$A.mode -eq 'open') { @('1148', '1001') } else { @('1001', '1148') }", F.PS)
        seen = {}

        def runner(argv, **kw):                                           # MOCK PowerShell runner: records the arguments
            seen.update(json.loads(base64.b64decode(kw["env"][winps.ENV]).decode("utf-8")))
            return __import__("types").SimpleNamespace(stdout='{"cls": "Notepad", "title": "x"}', stderr="", returncode=0)
        target = os.path.join(tempfile.mkdtemp(), "here.txt")
        open(target, "w").close()
        with self.assertRaises(RuntimeError):
            F.fill(target, "open", runner=runner)
        self.assertEqual(seen.get("mode"), "open")
        with self.assertRaises(RuntimeError):
            F.fill(target, "save", runner=runner)
        self.assertEqual(seen.get("mode"), "save")


@unittest.skipUnless(os.name == "nt", "fills a real Windows Save As dialog")
class RealSaveAs(unittest.TestCase):
    """A real common Save dialog (the same IFileSaveDialog apps use), opened by a helper PowerShell process that then writes
    to whatever path the dialog returns - so 'checked on disk' proves the path went through the real dialog."""
    def test_real_save_dialog(self):
        import shutil
        from pacman_ai.winapp import desktop_win as d
        tmp = tempfile.mkdtemp(prefix="pakman dialog ")
        self.addCleanup(shutil.rmtree, tmp, True)
        title = f"Pakman save test {os.getpid()}"
        target = os.path.join(tmp, f"pakman dialog saved {os.getpid()}.txt")
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.SaveFileDialog; "
              f"$d.Title = '{title}'; $d.Filter = 'Text|*.txt|All|*.*'; "
              "if ($d.ShowDialog() -eq 'OK') { Set-Content -LiteralPath $d.FileName -Value 'dialog test' -Encoding UTF8; 'SAVED ' + $d.FileName }")
        proc = subprocess.Popen(["powershell", "-NoProfile", "-STA", "-Command", ps], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        out, end = "", time.time() + 30
        while time.time() < end:
            time.sleep(0.5)
            if not any(title in t for _h, t in d._windows()):
                continue
            try:
                d.focus(title, wait=3)                      # a dialog opened by a background process may not be in front yet
            except Exception:  # noqa: BLE001
                pass
            try:
                out = F.fill(target, "save")                # raises when the dialog wasn't in front / wasn't saved
            except RuntimeError as e:
                out = str(e)
                if "isn't a Save/Open dialog" in out:
                    continue
            break
        self.assertIn("checked on disk", out)
        stdout, _ = proc.communicate(timeout=15)
        saved_to = stdout.split("SAVED ", 1)[1].strip() if "SAVED " in stdout else ""
        self.assertTrue(saved_to and os.path.samefile(saved_to, target), stdout)        # 8.3 short vs long temp path names
        with open(target, encoding="utf-8-sig") as f:
            self.assertEqual(f.read().strip(), "dialog test")


if __name__ == "__main__":
    unittest.main()
