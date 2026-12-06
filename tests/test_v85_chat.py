"""Chat reliability: the conversation is saved and restored, Stop really stops, no double sends, edit/delete/regenerate."""
import threading
import time
import types
import unittest

from base import PMCase
from pacman_ai.winapp.gui import GuiApi


class ChatTests(PMCase):
    def make(self):
        app = self.make_app()
        app.voice = None
        return app, GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)

    def wait(self, cond, n=100):
        for _ in range(n):
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_send_follow_up_restart_restores_conversation(self):
        app, g = self.make()
        app.ask = lambda prompt, **kw: types.SimpleNamespace(answer="echo: " + prompt, ok=True)
        g.send({"text": "hello there", "speak": False})
        self.assertTrue(self.wait(lambda: g._busy == 0 and len(g.transcript) >= 2))
        g.send({"text": "and a follow-up", "speak": False})
        self.assertTrue(self.wait(lambda: g._busy == 0 and len(g.transcript) >= 4))
        g2 = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)                # "restart the application"
        self.assertEqual([m["text"] for m in g2.transcript], ["hello there", "echo: hello there", "and a follow-up", "echo: and a follow-up"])
        self.assertEqual(len({m["id"] for m in g2.transcript}), 4)
        g2.add("you", "after restart")
        self.assertEqual(g2.transcript[-1]["id"], 5)

    def test_damaged_history_file_is_not_fatal(self):
        app, g = self.make()
        g._chat_file().write_text("{ not json", encoding="utf-8")
        g2 = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        self.assertEqual(g2.transcript, [])
        g2.add("you", "still works")
        self.assertEqual(len(g2.transcript), 1)

    def test_stop_drops_the_late_answer_and_cuts_the_model_call(self):
        app, g = self.make()
        gate = threading.Event()
        cancelled = []
        app.orchestrator.cancel_all = lambda: cancelled.append(1)
        def slow(prompt, **kw):
            gate.wait(5)
            return types.SimpleNamespace(answer="a late answer", ok=True)
        app.ask = slow
        g.send({"text": "write me an essay", "speak": False})
        self.assertEqual(g._busy, 1)
        self.assertEqual(g.stop({})["stopped"], 1)
        self.assertEqual(cancelled, [1])
        self.assertEqual(g._busy, 0)
        gate.set()
        time.sleep(0.3)
        texts = [m["text"] for m in g.transcript]
        self.assertNotIn("a late answer", texts)
        self.assertIn("Stopped.", texts)
        self.assertEqual(g.stop({})["stopped"], 0)

    def test_double_submit_is_ignored_but_a_repeat_later_is_not(self):
        app, g = self.make()
        asked = []
        app.ask = lambda prompt, **kw: asked.append(prompt) or types.SimpleNamespace(answer="ok", ok=True)
        g.send({"text": "open youtube", "speak": False})
        self.assertTrue(g.send({"text": "open youtube", "speak": False}).get("duplicate"))
        self.assertTrue(self.wait(lambda: g._busy == 0))
        self.assertEqual(asked, ["open youtube"])
        g._last_send = ("open youtube", time.time() - 5)
        g.send({"text": "open youtube", "speak": False})
        self.assertTrue(self.wait(lambda: len(asked) == 2))

    def test_failed_request_keeps_your_message_and_explains(self):
        app, g = self.make()
        def boom(prompt, **kw):
            raise ConnectionError("connection refused")
        app.ask = boom
        g.send({"text": "do the thing", "speak": False})
        self.assertTrue(self.wait(lambda: g._busy == 0 and len(g.transcript) >= 2))
        self.assertEqual(g.transcript[0]["text"], "do the thing")
        self.assertEqual(g.transcript[1]["who"], "system")
        self.assertIn("your message is still above", g.transcript[1]["text"])

    def test_delete_edit_and_regenerate(self):
        app, g = self.make()
        for who, t in (("you", "first question"), ("pacman", "first answer"), ("you", "second question [notes.txt]"), ("pacman", "second answer")):
            g.add(who, t)
        ids = [m["id"] for m in g.transcript]
        r = g.message({"id": ids[3], "action": "rewind"})                      # regenerate on an answer rewinds to its question
        self.assertEqual(r["text"], "second question")                         # the "[file]" suffix is not part of what you typed
        self.assertEqual([m["text"] for m in g.transcript], ["first question", "first answer"])
        g.message({"id": ids[1], "action": "delete"})
        self.assertEqual([m["text"] for m in g.transcript], ["first question"])
        with self.assertRaises(ValueError):
            g.message({"id": 999, "action": "delete"})
        g2 = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        self.assertEqual(len(g2.transcript), 1)                                # deletions persist too

    def test_conversations_new_switch_delete_and_restart(self):
        app, g = self.make()
        first = g.active
        g.add("you", "talk about cats")
        g.add("pacman", "cats are great")
        self.assertEqual(g.conversation({"action": "new"})["ok"], True)
        second = g.active
        self.assertNotEqual(first, second)
        self.assertEqual(g.transcript, [])                                     # separate history
        self.assertEqual(g.conversation({"action": "new"})["id"], second)      # an empty one is reused, not piled up
        g.add("you", "talk about dogs")
        g2 = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)       # restart
        self.assertEqual(g2.active, second)
        self.assertEqual({c["title"] for c in g2.state_convs()}, {"talk about cats", "talk about dogs"})
        g2.conversation({"action": "switch", "id": first})
        self.assertEqual([m["text"] for m in g2.transcript], ["talk about cats", "cats are great"])
        g2.conversation({"action": "delete", "id": first})
        self.assertEqual(list(g2.convs), [second])
        self.assertEqual(g2.active, second)
        g2.conversation({"action": "delete", "id": second})                    # deleting the last one leaves a fresh empty one
        self.assertEqual(len(g2.convs), 1)
        self.assertEqual(g2.transcript, [])
        with self.assertRaises(ValueError):
            g2.conversation({"action": "switch", "id": "nope"})

    def test_late_reply_does_not_land_in_another_conversation(self):
        app, g = self.make()
        gate = threading.Event()
        app.ask = lambda prompt, **kw: (gate.wait(5), types.SimpleNamespace(answer="late", ok=True))[1]
        g.send({"text": "slow question", "speak": False})
        g.conversation({"action": "new"})
        gate.set()
        time.sleep(0.3)
        self.assertEqual(g.transcript, [])
        self.assertNotIn("late", [m["text"] for c in g.convs.values() for m in c["messages"]])

    def test_old_single_chat_file_is_adopted(self):
        import json
        from pacman_ai import paths
        app, g = self.make()
        g._chat_file().unlink(missing_ok=True)
        (paths.home() / "chat.json").write_text(json.dumps([{"who": "you", "text": "from before", "ts": 1.0}, {"who": "pacman", "text": "yes", "ts": 2.0}]), encoding="utf-8")
        g2 = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        self.assertEqual([m["text"] for m in g2.transcript], ["from before", "yes"])

    def test_ai_status_separates_the_facts(self):
        app, g = self.make()
        g._ai = (time.time(), {"installed": True, "running": False, "reachable": False, "model": "m", "model_installed": True, "loaded": False, "on_gpu_pct": None, "gpu": ""})
        st = g.ai_status()
        self.assertTrue(st["installed"])
        self.assertFalse(st["running"])
        self.assertFalse(st["reachable"])
        self.assertIsNone(st["responding"])                                    # never asked: unknown, not "connected"
        g._last_reply = (time.time(), False, "ConnectionError: refused")
        self.assertFalse(g.ai_status()["responding"])
        self.assertIn("refused", g.ai_status()["last_error"])

    def test_cancel_task(self):
        app, g = self.make()
        self.assertFalse(g.task_action({"action": "cancel", "id": 9999})["ok"])

    def test_answer_streams_sentence_by_sentence(self):
        import json as _j
        from pacman_ai.core.brain import Backend
        gate = threading.Event()

        class Streamer(Backend):
            kind, name, streams = "local", "ollama", True

            def available(self):
                return True

            def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, tools=None, stream=None):
                full = _j.dumps({"final": "The first sentence is ready. The second one comes later."})
                if stream is not None:
                    stream.begin_call("json")
                    cut = full.index("later") - 8
                    for i in range(0, cut, 6):
                        stream.token(full[i:min(cut, i + 6)])
                    gate.wait(5)                                         # the model is still "writing" here
                    for i in range(cut, len(full), 6):
                        stream.token(full[i:i + 6])
                return full

        app, g = self.make()
        app.router.backends = {"ollama": Streamer(), "offline": app.router.backends["offline"]}
        g.send({"text": "tell me something", "speak": False})
        self.assertTrue(self.wait(lambda: "first sentence" in g.state_live()))
        self.assertEqual(g.state_live(), "The first sentence is ready.")           # visible while still generating
        self.assertEqual(g._busy, 1)
        gate.set()
        self.assertTrue(self.wait(lambda: g._busy == 0 and len(g.transcript) >= 2))
        self.assertEqual(g.transcript[-1]["text"], "The first sentence is ready. The second one comes later.")
        self.assertEqual(g.state_live(), "")                                      # the preview is gone once the real answer is saved

    def test_page_tools_run_real_tools_and_refuse_others(self):
        import os
        app, g = self.make()
        d = os.path.join(self.home, "docs_here")
        os.makedirs(d)
        open(os.path.join(d, "report-final.txt"), "w").write("hello")
        r = g.tool({"tool": "fs.list", "args": {"path": d}})
        self.assertTrue(r["ok"], r)
        self.assertIn("report-final.txt", r["output"])
        with self.assertRaises(ValueError):
            g.tool({"tool": "terminal.run", "args": {"cmd": "whoami"}})          # not on the page's safe list
        self.assertFalse(g.tool({"tool": "fs.read", "args": {"path": os.path.join(d, "nope.txt")}})["ok"])

    def test_agents_page_status_tools_work(self):
        app, g = self.make()
        for t in ("autopilot.status", "bg.list", "mission.status", "overnight.list"):
            r = g.tool({"tool": t, "args": {}})
            self.assertTrue(r["ok"], (t, r))
            self.assertTrue(r["output"].strip(), t)

    def test_clear_persists(self):
        app, g = self.make()
        g.add("you", "x")
        g.clear({})
        self.assertEqual(GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None).transcript, [])


if __name__ == "__main__":
    unittest.main()
