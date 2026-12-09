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
        targets = critical_files(platform="nt", environ=env)
        normalized = {p.lower().replace("/", "\\") for p in targets}

        self.assertIn(r"c:\windows\system32\drivers\etc\hosts", normalized)
        self.assertIn(r"c:\users\caleb\.ssh\authorized_keys", normalized)
        self.assertIn(r"c:\users\caleb\.ssh\config", normalized)
        self.assertIn(r"c:\users\caleb\documents\powershell\microsoft.powershell_profile.ps1", normalized)
        self.assertIn(r"c:\users\caleb\appdata\roaming\microsoft\windows\powershell\psreadline\consolehost_history.txt", normalized)
        self.assertFalse(any(p.startswith("/etc/") or p.startswith("~/.") for p in targets))

    def test_windows_high_impact_targets_are_case_insensitive_windows_paths(self):
        env = {"USERPROFILE": r"C:\Users\Caleb", "WINDIR": r"C:\Windows"}
        high = high_impact_files(platform="nt", environ=env)
        self.assertEqual(
            high,
            {
                r"c:\windows\system32\drivers\etc\hosts",
                r"c:\users\caleb\.ssh\authorized_keys",
            },
        )

    def test_posix_targets_remain_available_for_test_harnesses(self):
        targets = critical_files(platform="posix", environ={}, home="/home/test")
        self.assertIn("/etc/passwd", targets)
        self.assertIn("~/.ssh/authorized_keys", targets)
        self.assertIn("/etc/ld.so.preload", high_impact_files(platform="posix"))


if __name__ == "__main__":
    unittest.main()
