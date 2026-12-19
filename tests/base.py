"""Shared test helpers: an isolated PACMAN_HOME per test and a scripted fake AI backend."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import posix_harness  # noqa: E402  - test support only (developer container); does nothing on Windows

posix_harness.install()

from pacman_ai.core.brain import Backend  # noqa: E402
from pacman_ai.security.approvals import Approver  # noqa: E402


class Scripted(Backend):
    """A fake model that replies with pre-written JSON actions, in order."""
    kind, name = "local", "ollama"

    def __init__(self, replies):
        self.replies, self.seen, self.systems = list(replies), [], []

    def available(self):
        return True

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False):
        self.seen.append(messages[-1]["content"])
        self.systems.append(system)
        r = self.replies.pop(0) if self.replies else {"final": "(script ended)"}
        return r if isinstance(r, str) else json.dumps(r)


class AlwaysYes(Approver):
    def __init__(self):
        self.requests = []

    def request(self, req):
        self.requests.append(req)
        return True


class PMCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir=tempfile.gettempdir() if os.path.isdir("/tmp") else None, prefix="pmt")
        os.environ["PACMAN_HOME"] = self.home
        self.addCleanup(shutil.rmtree, self.home, True)
        self._apps = []

    def tearDown(self):
        for a in self._apps:
            try:
                a.stop_services()
            except Exception:
                pass

    def make_app(self, **kw):
        from pacman_ai.app import PacMan
        app = PacMan(**kw)
        # most tests script the model on purpose; the instant path and direct answers have their own tests (test_v74_speed.py)
        app.cfg.set("brain.fast_path", False)
        app.cfg.set("brain.direct_answer", False)
        app.cfg.set("brain.smalltalk", False)                    # instant small talk has its own tests (test_v79_speed_audit.py)
        app.cfg.set("brain.lean_prompt", False)                  # likewise the small prompt
        self._apps.append(app)
        return app

    def script(self, app, replies):
        b = Scripted(replies)
        app.router.backends = {"ollama": b, "offline": app.router.backends["offline"]}
        return b
