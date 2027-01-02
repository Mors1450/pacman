import unittest

from pacman_ai.core.specialists import get


class GameToolScopeTests(unittest.TestCase):
    def test_windows_operator_can_search_install_and_uninstall_steam_games(self):
        operator = get("windows_operator")
        self.assertTrue(operator.allows("game.search"))
        self.assertTrue(operator.allows("game.install"))
        self.assertTrue(operator.allows("game.uninstall"))


if __name__ == "__main__":
    unittest.main()
