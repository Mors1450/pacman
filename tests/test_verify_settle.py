"""A tool check re-observes for a few seconds before failing (CI-Windows run 50872171878: Explorer opened the folder, but its
window wasn't in the list at the single instant the check ran). Real runtime and verifier scope; the tools are FAKES."""
from base import PMCase
from test_v90_operator_missions import add_test_tools
from pacman_ai.ext.registry import Tool


class VerifySettles(PMCase):
    def run_with_windows(self, outputs):
        app = self.make_app()
        add_test_tools(app)
        app.opmissions.backoff_base = 0.01
        app.opmissions.VERIFY_SETTLE_S = 2.0
        seen = []

        def windows():                                     # FAKE app.windows: the folder's window appears late (or never)
            seen.append(1)
            return outputs[min(len(seen), len(outputs)) - 1]
        app.registry.register(Tool("app.windows", "FAKE windows", {}, windows, 0, "test"))
        mid = app.opmissions.create("open the folder", [
            {"tool": "t.once", "args": {"tag": "a"}, "verify": {"kind": "tool", "tool": "app.windows", "expect": "pakman-folder"}}],
            specialist="tester", interactive=False, start=True)
        return app.opmissions.wait(mid, 20), app.opmissions.get(mid)["steps"][0], seen

    def test_a_window_that_appears_a_moment_later_passes(self):
        state, step, seen = self.run_with_windows(["Notepad", "Notepad", "Notepad; pakman-folder - File Explorer"])
        self.assertEqual(state, "completed")
        self.assertEqual(step["verification"]["status"], "passed")
        self.assertEqual(len(seen), 3)

    def test_a_window_that_never_appears_still_fails(self):
        state, step, seen = self.run_with_windows(["Notepad"])
        self.assertEqual(step["verification"]["status"], "failed")
        self.assertGreater(len(seen), 2)                   # it looked again before giving up
