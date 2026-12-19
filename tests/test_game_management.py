import unittest

from pacman_ai.computer import games


class SteamGameHandoff(unittest.TestCase):
    def test_search_parses_only_valid_numeric_app_ids(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, n):
                return b'{"items":[{"id":730,"name":"Counter-Strike 2","type":"game"},{"id":"bad","name":"Bad"},{"id":12,"name":""}]}'
        old = games.urllib.request.urlopen
        games.urllib.request.urlopen = lambda *a, **k: Response()
        try:
            self.assertEqual(games.search("Counter-Strike 2"), [
                {"appid": 730, "name": "Counter-Strike 2", "type": "game"}
            ])
        finally:
            games.urllib.request.urlopen = old

    def test_exact_match_resolves_and_opens_only_steam_uri(self):
        calls = []
        result = games.install("Counter-Strike 2",
                               search_fn=lambda q, n: [{"appid": 730, "name": "Counter-Strike 2"}],
                               open_action=lambda appid, action: calls.append((appid, action)))
        self.assertEqual(calls, [(730, "install")])
        self.assertIn("Steam's install flow", result)
        self.assertIn("has not claimed the game is installed", result)

    def test_ambiguous_match_does_not_open_anything(self):
        calls = []
        with self.assertRaises(games.GameError):
            games.install("Counter Strike game",
                          search_fn=lambda q, n: [
                              {"appid": 730, "name": "Counter-Strike 2"},
                              {"appid": 10, "name": "Counter-Strike"}
                          ],
                          open_action=lambda *a: calls.append(a))
        self.assertEqual(calls, [])

    def test_uninstall_uses_steam_confirmation_flow_not_file_deletion(self):
        calls = []
        result = games.uninstall("Portal 2",
                                 search_fn=lambda q, n: [{"appid": 620, "name": "Portal 2"}],
                                 open_action=lambda appid, action: calls.append((appid, action)))
        self.assertEqual(calls, [(620, "uninstall")])
        self.assertIn("Review Steam's confirmation", result)

    def test_invalid_app_id_and_non_windows_are_refused(self):
        with self.assertRaises(games.GameError):
            games.open_steam_action("../730", "install", startfile=lambda _: None, is_windows=True)
        with self.assertRaises(games.GameError):
            games.open_steam_action(730, "install", startfile=lambda _: None, is_windows=False)

    def test_startfile_receives_only_validated_steam_uri(self):
        calls = []
        games.open_steam_action("730", "install", startfile=calls.append, is_windows=True)
        self.assertEqual(calls, ["steam://install/730"])


if __name__ == "__main__":
    unittest.main()
