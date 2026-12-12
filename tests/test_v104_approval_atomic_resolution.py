import threading
import unittest

from pacman_ai.security.approvals import ApprovalBroker, ApprovalRequest


class _Config:
    def get(self, _key, default=None):
        return default


class _Bus:
    def publish(self, *_args, **_kwargs):
        pass


class _Permissions:
    def __init__(self):
        self.grants = []

    def grant(self, tool):
        self.grants.append(tool)


class ApprovalAtomicResolutionTests(unittest.TestCase):
    def make_broker_with_pending(self, req):
        permissions = _Permissions()
        broker = ApprovalBroker(_Config(), _Bus(), permissions)
        event = threading.Event()
        req.id = 17
        with broker._lock:
            broker._pending[req.id] = (req, event)
        return broker, permissions, event

    def test_second_resolution_cannot_overwrite_first_approval(self):
        req = ApprovalRequest(tool="screen.agent", summary="Open a document", level=3,
                              reason="User approval required", args={"goal": "Open a document"})
        broker, _permissions, event = self.make_broker_with_pending(req)

        self.assertTrue(broker.resolve(req.id, True))
        self.assertFalse(broker.resolve(req.id, False))
        self.assertIs(req.result, True)
        self.assertTrue(event.is_set())

    def test_emergency_stop_denial_cannot_be_overwritten_by_late_approval(self):
        req = ApprovalRequest(tool="screen.agent", summary="Send a message", level=3,
                              reason="User approval required", args={"goal": "Send a message"})
        broker, _permissions, event = self.make_broker_with_pending(req)

        self.assertEqual(broker.cancel_all(), 1)
        self.assertFalse(broker.resolve(req.id, True))
        self.assertIs(req.result, False)
        self.assertTrue(event.is_set())

    def test_late_approval_is_rejected_after_timeout(self):
        req = ApprovalRequest(tool="screen.agent", summary="Open a document", level=3,
                              reason="User approval required", args={"goal": "Open a document"})
        broker, _permissions, event = self.make_broker_with_pending(req)
        req.created -= 121

        self.assertFalse(broker.resolve(req.id, True))
        self.assertIs(req.result, False)
        self.assertTrue(event.is_set())
        self.assertNotIn(req.id, broker._pending)

    def test_remembered_low_risk_grant_occurs_only_for_winning_resolution(self):
        req = ApprovalRequest(tool="fs.write", summary="Write a file", level=2,
                              reason="User approval required")
        broker, permissions, _event = self.make_broker_with_pending(req)

        self.assertTrue(broker.resolve(req.id, True, remember=True))
        self.assertFalse(broker.resolve(req.id, False))
        self.assertEqual(permissions.grants, ["fs.write"])


if __name__ == "__main__":
    unittest.main()
