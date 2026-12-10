"""Windows file-integrity targets must be native profile/system paths."""
import unittest

from pacman_ai.security.filescan import critical_files, high_impact_files


class WindowsIntegrityTargetsTests(unittest.TestCase):
    def test_windows_targets_use_windows_profile_and_system_locations(self):
        env = {
            "USERPROFILE": r"C:\Users\Caleb",
            "APPDATA": r"C:\Users\Caleb\AppData\Roaming",
            "WINDIR": r"C:\Windows",
        }
        targets = critical_files(environ=env)
        normalized = {p.lower().replace("/", "\\") for p in targets}

        self.assertIn(r"c:\windows\system32\drivers\etc\hosts", normalized)
        self.assertIn(r"c:\users\caleb\.ssh\authorized_keys", normalized)
        self.assertIn(r"c:\users\caleb\.ssh\config", normalized)
        self.assertIn(r"c:\users\caleb\documents\powershell\microsoft.powershell_profile.ps1", normalized)
        # PSReadLine history changes with every command typed: watching it only produced false "tampered" alerts
        self.assertFalse(any("consolehost_history" in p for p in normalized))
        self.assertFalse(any(p.startswith("/etc/") or p.startswith("~/.") for p in targets))

    def test_windows_high_impact_targets_are_case_insensitive_windows_paths(self):
        env = {"USERPROFILE": r"C:\Users\Caleb", "WINDIR": r"C:\Windows"}
        high = high_impact_files(environ=env)
        self.assertEqual(
            high,
            {
                r"c:\windows\system32\drivers\etc\hosts",
                r"c:\users\caleb\.ssh\authorized_keys",
            },
        )


if __name__ == "__main__":
    unittest.main()
