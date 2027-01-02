import unittest

from pacman_ai.core.specialists import get


class DesktopMediaScopeTests(unittest.TestCase):
    def test_windows_operator_can_show_found_photos(self):
        operator = get("windows_operator")
        self.assertTrue(operator.allows("image.show"))


if __name__ == "__main__":
    unittest.main()
