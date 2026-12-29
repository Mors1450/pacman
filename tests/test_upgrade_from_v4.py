"""Upgrading from the released v4 keeps your data (winapp/upgradecheck.py). The REAL v4 source (the commit the published
v4-latest installer was built from, efca1ab) writes a data folder - settings, memories, a note, an encrypted Vault - then
the new version opens that same folder. Python source of both versions, on any machine with git history; the installer
version of this (v4 Pakman-Setup.exe -> new Pakman-Setup.exe) runs in windows/e2e.ps1 on CI-Windows."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V4 = "efca1ab"

V4_WRITES = r"""
import sys, os
sys.path.insert(0, sys.argv[1])
from pacman_ai.cli import make_app
app = make_app(prompt_vault=False)
app.memory.add("PAKMAN-UPGRADE-MARKER my locker code is 4321", "fact")
app.memory.add("I prefer short answers", "preference")
try:
    app.notes.add("v4 note: buy bulbs")
except Exception:
    pass
app.vault.init("old-version-password")
app.vault.set("openai", "sk-old-version-key-1234567890abcdef")
app.vault.lock()
app.cfg.set("voice.rate", 1.1)
app.stop_services()
print("v4 wrote data")
"""


def _has_v4() -> bool:
    r = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", V4 + "^{commit}"], capture_output=True)
    return r.returncode == 0


@unittest.skipUnless(_has_v4(), "needs the git history with the v4 release commit")
class UpgradeFromV4(unittest.TestCase):
    def test_new_version_reads_what_v4_saved(self):
        old = tempfile.mkdtemp(prefix="pm-v4-src-")
        home = tempfile.mkdtemp(prefix="pm-v4-data-")
        subprocess.run(["git", "-C", str(ROOT), "worktree", "add", "-q", "--detach", old, V4], check=True)
        self.addCleanup(lambda: subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", old], capture_output=True))
        env = {**os.environ, "PACMAN_HOME": home, "PACMAN_NO_AUTODOWNLOAD": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        script = Path(old) / "_v4_writes.py"
        script.write_text(V4_WRITES, encoding="utf-8")
        r = subprocess.run([sys.executable, str(script), old], env=env, capture_output=True, text=True, timeout=300, cwd=old)
        self.assertIn("v4 wrote data", r.stdout, r.stderr[-1500:])
        vault_before = (Path(home) / "vault.enc").read_bytes()
        out = Path(home).parent / f"upgrade-{os.getpid()}.json"
        env2 = {**env, "PACMAN_UPGRADE_MARKER": "PAKMAN-UPGRADE-MARKER"}
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from pacman_ai.winapp import upgradecheck; "
                "sys.exit(upgradecheck.run(sys.argv[2]))")
        r = subprocess.run([sys.executable, "-c", code, str(ROOT), str(out)], env=env2, capture_output=True, text=True, timeout=300,
                           cwd=str(ROOT))
        res = json.loads(out.read_text(encoding="utf-8"))
        bad = [c for c in res["checks"] if c["status"] != "pass"]
        self.assertEqual(bad, [], r.stderr[-1500:])
        names = {c["name"] for c in res["checks"]}
        for must in ("memories kept", "the old version's memory is found by search", "new version's tables added to the old database",
                     "Vault file kept, unchanged and still locked", "audit log still verifies"):
            self.assertIn(must, names)
        self.assertEqual((Path(home) / "vault.enc").read_bytes(), vault_before)
        # and the new version can unlock the OLD vault with the old password
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from pacman_ai.cli import make_app; a = make_app(prompt_vault=False); "
                "a.vault.unlock('old-version-password'); print('KEY-OK' if (a.vault.get('openai') or '').startswith('sk-old-version') else 'KEY-BAD'); "
                "print('RATE', a.cfg.get('voice.rate')); a.stop_services()")
        r = subprocess.run([sys.executable, "-c", code, str(ROOT)], env=env, capture_output=True, text=True, timeout=300, cwd=str(ROOT))
        self.assertIn("KEY-OK", r.stdout, r.stderr[-1500:])
        self.assertIn("RATE 1.1", r.stdout)
        print(f"\nUPGRADE FROM v4: {res['passed']} checks passed; the old Vault unlocks with the old password; settings kept")


if __name__ == "__main__":
    unittest.main()
