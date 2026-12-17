"""Mission approval grants cannot outlive a concurrent cancellation or Emergency Stop."""
import threading

from base import PMCase
from test_v90_operator_missions import add_test_tools


class MissionApprovalCancellationRaceTests(PMCase):
    def test_emergency_stop_revokes_grant_created_by_inflight_approval(self):
        app = self.make_app()
        add_test_tools(app)
        mid = app.opmissions.create(
            "approve a risky action",
            [{"tool": "t.risky", "args": {"to": "race-target"}}],
            specialist="tester",
            interactive=False,
            start=True,
        )
        self.assertEqual(app.opmissions.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")

        # Keep the approval worker from starting the step: this test isolates the
        # authorization race, not tool execution.
        app.opmissions._pump = lambda: None
        entered_issue = threading.Event()
        release_issue = threading.Event()
        original_issue = app.grants.issue

        def blocked_issue(*args, **kwargs):
            entered_issue.set()
            if not release_issue.wait(5):
                raise AssertionError("test did not release the approval grant operation")
            return original_issue(*args, **kwargs)

        app.grants.issue = blocked_issue
        approval_result = []
        approval = threading.Thread(target=lambda: approval_result.append(app.opmissions.approve(mid, 1)))
        approval.start()
        self.assertTrue(entered_issue.wait(5), "approval did not reach grant creation")

        stopped = threading.Event()

        def emergency_stop():
            app.guardian.emergency_stop("approval race regression")
            stopped.set()

        stop = threading.Thread(target=emergency_stop)
        stop.start()
        # Guardian flips the stop state before its event handler waits for the
        # runtime lock held by the in-flight approval.
        deadline = __import__("time").time() + 5
        while not app.guardian.estopped and __import__("time").time() < deadline:
            __import__("time").sleep(0.01)
        self.assertTrue(app.guardian.estopped, "Emergency Stop did not engage")

        release_issue.set()
        approval.join(5)
        stop.join(5)
        self.assertFalse(approval.is_alive())
        self.assertFalse(stop.is_alive())
        self.assertEqual(app.opmissions.wait(mid, 10, until={"cancelled"}), "cancelled")
        self.assertEqual(
            app.db.one("SELECT COUNT(*) AS n FROM approval_grants WHERE scope LIKE ? AND revoked=0 AND used_at IS NULL",
                       (f"mission:{mid}:%",))["n"],
            0,
            "a grant created during approval must be revoked by Emergency Stop",
        )
        self.assertNotIn("risky:race-target", __import__("test_v90_operator_missions").CALLS)


if __name__ == "__main__":
    import unittest
    unittest.main()
