import os
import types
import unittest

from base import PMCase
from pacman_ai.computer import camera


class Script(unittest.TestCase):
    def test_paths_are_quoted_for_powershell(self):
        s = camera.script("C:\\Users\\o'neil\\PacMan\\screens", "camera_1.jpg")
        self.assertIn("GetFolderFromPathAsync('C:\\Users\\o''neil\\PacMan\\screens')", s)    # a quote in the path can't break out
        self.assertIn("CapturePhotoToStorageFileAsync", s)
        self.assertIn("$mc.Dispose()", s)                                                    # never leaves the camera on

    def test_errors_are_explained_with_the_exact_setting(self):
        self.assertIn("Let desktop apps access your camera", camera.explain("ERR UnauthorizedAccessException 80070005 Access is denied."))
        self.assertIn("No webcam found", camera.explain("ERR Exception C00DABE0 No capture devices are available."))
        self.assertIn("busy", camera.explain("ERR Exception C00D3704 The hardware resource is in use"))
        self.assertIn("capture failed", camera.explain("ERR Weird 1234 something"))


class Snap(PMCase):
    def test_failure_is_honest_and_success_needs_a_real_file(self):
        def blocked(cmd, **k):                                                  # labelled fake PowerShell
            return types.SimpleNamespace(stdout="ERR UnauthorizedAccessException 80070005 Access is denied.\n", stderr="", returncode=0)
        with self.assertRaises(RuntimeError) as e:
            camera.snap(run=blocked)
        self.assertIn("Privacy & security > Camera", str(e.exception))

        def lies(cmd, **k):                                                     # says OK but wrote nothing: not a success
            return types.SimpleNamespace(stdout="OK\n", stderr="", returncode=0)
        with self.assertRaises(RuntimeError):
            camera.snap(run=lies)

        def works(cmd, **k):
            import base64
            import re
            script = base64.b64decode(cmd[-1]).decode("utf-16-le")
            folder = re.search(r"GetFolderFromPathAsync\('(.*?)'\)", script).group(1)
            name = re.search(r"CreateFileAsync\('(.*?)'", script).group(1)
            with open(os.path.join(folder, name), "wb") as f:
                f.write(b"\xff\xd8jpeg")
            return types.SimpleNamespace(stdout="OK\n", stderr="", returncode=0)
        self.assertTrue(camera.snap(run=works).endswith(".jpg"))


@unittest.skipUnless(os.name == "nt", "real Windows MediaCapture (Unit-Windows evidence; CI has no webcam)")
class RealWindows(PMCase):
    def test_real_capture_or_an_honest_reason(self):
        try:
            p = camera.snap()
        except RuntimeError as e:
            self.assertRegex(str(e), r"No webcam found|blocking camera access|busy|capture failed")
        else:
            self.assertTrue(os.path.getsize(p) > 0)
