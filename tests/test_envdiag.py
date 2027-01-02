"""PATH / environment diagnostics (blueprint 598). Pure analysis on sample PATHs (labelled); the real registry PATH is read on
Windows."""
import ntpath
import os
import unittest

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.winapp import envdiag as E


class Analyse(PMCase):
    def test_missing_duplicate_empty_unset_and_length(self):
        raw = {"system": r"C:\Windows\system32;C:\Old\Tool;;C:\Windows\System32\\",
               "user": r"%NOPE_NOT_SET%\bin;C:\Users\me\AppData\Local\Microsoft\WindowsApps;" + "C:\\x" * 700}
        dirs = {r"c:\windows\system32", r"c:\users\me\appdata\local\microsoft\windowsapps", "c:\\x"}
        found = E.analyse(raw, expand=lambda s: s, isdir=lambda p: ntpath.normcase(p).rstrip("\\/") in dirs or p.lower().startswith("c:\\x"))
        text = "\n".join(f"{lv} {t}" for lv, t in found)
        self.assertIn(r"C:\Old\Tool (system PATH) doesn't exist", text)
        self.assertIn("is in the PATH twice (system and system)", text)
        self.assertIn("empty entry in the system PATH", text)
        self.assertIn("%NOPE_NOT_SET%\\bin uses a variable that isn't set", text)
        self.assertIn("the user PATH is", text)
        self.assertEqual(E.analyse({"system": r"C:\A", "user": ""}, expand=lambda s: s, isdir=lambda p: True), [])

    def test_which_prefers_the_first_and_names_the_store_stub(self):
        stub = r"C:\Users\me\AppData\Local\Microsoft\WindowsApps"
        real = r"C:\Python313"
        files = {ntpath.join(stub, "python.exe"), ntpath.join(real, "python.exe")}
        out = E.describe_which("python", path=f"{stub};{real}", pathext=".EXE", isfile=lambda p: p in files)
        self.assertIn("runs " + ntpath.join(stub, "python.exe"), out)
        self.assertIn("Microsoft Store shortcut", out)
        self.assertIn("a real one is further down (" + ntpath.join(real, "python.exe"), out)
        self.assertEqual(E.describe_which("nothing", path=real, pathext=".EXE", isfile=lambda p: False), "'nothing' isn't on your PATH.")

    def test_secret_values_are_never_shown(self):
        lines = E.environment({"OPENAI_API_KEY": "sk-123", "GITHUB_TOKEN": "ghp_x", "DB_PASSWORD": "p", "HOMEDRIVE": "C:", "PATH": "x"})
        self.assertIn("HOMEDRIVE = C:", lines)
        joined = "\n".join(lines)
        for secret in ("sk-123", "ghp_x", "= p"):
            self.assertNotIn(secret, joined)
        self.assertIn("OPENAI_API_KEY = (set, hidden)", lines)
        self.assertNotIn("PATH", [ln.split(" ")[0] for ln in lines])

    def test_phrases(self):
        cases = {"check my path": ("env.check", {}), "is my path ok": ("env.check", {}), "which python is being used": ("env.which", {"command": "python"}),
                 "where is git installed": ("env.which", {"command": "git"}), "which node": ("env.which", {"command": "node"}),
                 "show my environment variables": ("env.vars", {})}
        for q, (tool, args) in cases.items():
            self.assertEqual(offline.intent(q), {"tool": tool, "args": args}, q)


@unittest.skipUnless(os.name == "nt", "the PATH lives in the Windows registry")
class RealRegistry(PMCase):
    def test_reads_the_stored_paths_and_reports(self):
        raw = E.registry_paths()
        self.assertTrue(raw["system"])                                  # every Windows install has a system PATH
        self.assertIn("system32", raw["system"].lower())
        out = E.report(raw)
        self.assertTrue(out.startswith("PATH: "))
        self.assertIn("Read-only", out)
