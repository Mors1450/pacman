"""Blueprint 315 (P0): when the AI provider dies in the MIDDLE of a task, the next provider carries on with the same
conversation - it sees the tool result already gathered, the finished tool is not run again, and you get one answer.
Two scripted local providers (labelled fakes: the first one 'goes down' after its first reply); the tool and file are real."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from base import PMCase
from pacman_ai.core.brain import Backend


class Dies(Backend):
    kind, name = "local", "ollama"

    def __init__(self, first):
        self.first, self.calls = first, 0

    def available(self):
        return True

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False):
        self.calls += 1
        if self.calls == 1:
            return json.dumps(self.first)
        raise ConnectionError("connection refused: the local AI stopped")


class Takes(Backend):
    kind, name = "local", "lmstudio"

    def __init__(self):
        self.seen = []

    def available(self):
        return True

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False):
        self.seen.append([m.get("content", "") for m in messages])
        return json.dumps({"final": "The note says: buy milk."})


class MidTaskFallback(PMCase):
    def test_second_provider_continues_with_the_tool_result(self):
        app = self.make_app()
        f = Path(tempfile.mkdtemp()) / "note.txt"
        f.write_text("buy milk", encoding="utf-8")
        reads = []
        tool = app.registry.get("fs.read")
        real = tool.fn
        tool.fn = lambda *a, **k: (reads.append(1), real(*a, **k))[1]
        self.addCleanup(setattr, tool, "fn", real)
        a, b = Dies({"tool": "fs.read", "args": {"path": str(f)}}), Takes()
        app.cfg.set("brain.preferred_provider", "ollama")
        app.router.backends = {"ollama": a, "lmstudio": b, "offline": app.router.backends["offline"]}
        r = app.orchestrator.run(f"read {f} and tell me what it says", source="user", use_history=False)
        self.assertEqual(r.answer.strip().splitlines()[0], "The note says: buy milk.")
        self.assertEqual(len(reads), 1)                                       # the finished step is not repeated
        self.assertTrue(b.seen and any("buy milk" in c for c in b.seen[0]))  # the new provider saw what step 1 found
        sw = [e for e in app.audit.tail(40) if e["kind"] == "brain_switched"]                 # and the switch is on record
        self.assertEqual((sw[-1]["data"]["to"], sw[-1]["data"]["failed"]), ("lmstudio", ["ollama"]))
        self.assertIn("fallback after ollama failed", app.router.last.reason)


if __name__ == "__main__":
    unittest.main()


class PhantomActions(PMCase):
    """'I've read the file' with no tool run (measured: qwen2.5:7b on CI) is sent back once: the model then really reads it.
    Scripted model (labelled); the file and tool are real."""
    def test_claimed_read_without_a_tool_is_made_real(self):
        from base import Scripted
        app = self.make_app()
        f = Path(tempfile.mkdtemp()) / "note.txt"
        f.write_text("buy milk", encoding="utf-8")
        b = self.script(app, [{"final": "I've read the file. It's about groceries."},
                              {"tool": "fs.read", "args": {"path": str(f)}}, {"final": "It says: buy milk."}])
        r = app.orchestrator.run(f"read {f} and tell me what it says", source="user", use_history=False)
        self.assertEqual(r.answer.strip().splitlines()[0], "It says: buy milk.")
        self.assertIn("NO tool ran", b.seen[1])
        self.assertEqual([s["tool"] for s in r.steps], ["fs.read"])

    def test_ordinary_chat_is_left_alone(self):
        from pacman_ai.core.orchestrator import phantom_action
        self.assertIsNone(phantom_action("Paris is the capital of France.", []))
        self.assertIsNone(phantom_action("I've read the file.", [{"tool": "fs.read", "ok": True}]))   # it really did
        self.assertIsNotNone(phantom_action("I just deleted it for you.", []))
        self.assertIsNone(phantom_action("I read that book last year and loved it.", []))        # chat about yourself
        self.assertIsNotNone(phantom_action("I opened Notepad for you.", []))
