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
        self.assertEqual(app.orchestrator.history, [{"role": "user", "content": "hello there"}, {"role": "assistant", "content": "echo: hello there"},
                                                   {"role": "user", "content": "and a follow-up"}, {"role": "assistant", "content": "echo: and a follow-up"}])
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
        self.assertEqual(app.orchestrator.history, [{"role": "user", "content": "talk about cats"}, {"role": "assistant", "content": "cats are great"}])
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
        self.assertEqual(g.state_live(), "The first sentence is ready. The second on")   # words show while still generating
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


class SystemPage(PMCase):
    def test_system_view_has_real_numbers_and_no_fake_gpu(self):
        import shutil
        import types
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        d = g.system_view()
        self.assertGreater(d["mem_pct"], 0)
        self.assertGreater(d["disk_pct"], 0)
        self.assertTrue(d["procs"])
        self.assertIn("running", d["ai"])
        if not shutil.which("nvidia-smi"):
            self.assertIsNone(d["gpus"])                      # no NVIDIA driver -> no GPU numbers, never invented
        self.assertIn("app.kill", GuiApi.PAGE_TOOLS)
        self.assertEqual(app.registry.get("app.kill").risk({"name": "chrome"})[0], 3)  # ending a program always asks (and names the PIDs)


class SecurityCenter(PMCase):
    def test_sorted_groups_quick_permissions_safe_mode_and_history(self):
        import types
        from pacman_ai.winapp.gui import GuiApi
        from pacman_ai.winapp import selfcheck
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g._sys_cache["checks"] = (time.time(), [
            {"name": "Graphics card", "ok": False, "detail": "no NVIDIA GPU", "fix": "", "cat": selfcheck.category("Graphics card")},
            {"name": "Microphone", "ok": False, "detail": "0 found", "fix": "open_mic_privacy", "cat": selfcheck.category("Microphone")}])
        app.security.raise_alert("high", "process", "a miner is using 584% CPU", "t:1")
        app.security.raise_alert("low", "system", "disk 91% full", "t:2")
        d = g.security_view()
        texts = {k: " ".join(r["text"] for r in v) for k, v in d["groups"].items()}
        self.assertIn("Graphics card", texts["optional"])        # a missing extra is NOT a threat
        self.assertNotIn("Graphics card", texts["critical"] + texts["setup"])
        self.assertIn("Microphone", texts["setup"])
        self.assertIn("miner", texts["critical"])
        self.assertIn("disk", texts["info"])
        home = g._home_alerts()
        self.assertTrue(any("miner" in h for h in home))
        self.assertFalse(any("disk" in h for h in home))           # low notices don't clutter Home
        g.security_action({"action": "ack", "id": d["groups"]["critical"][0]["id"]})
        self.assertNotIn("miner", " ".join(r["text"] for r in g.security_view()["groups"]["critical"]))
        g.security_action({"action": "quick", "area": "browser", "policy": "deny"})
        self.assertEqual(app.permissions.policy("browser.go"), "deny")
        g.security_action({"action": "quick", "area": "browser", "policy": ""})
        self.assertIsNone(app.permissions.policy("browser.go"))
        g.security_action({"action": "quick", "area": "files", "policy": "ask"})
        self.assertEqual((app.permissions.policy("fs.read"), app.permissions.policy("files.search")), ("ask", "ask"))
        g.security_action({"action": "safe_mode", "on": True})
        self.assertTrue(g.security_view()["safe_mode"])
        from pacman_ai.ext.registry import CallContext
        from pacman_ai.security.approvals import DenyApprover
        r = app.registry.call("clipboard.set", {"text": "x"}, CallContext(DenyApprover(), "user"))
        self.assertFalse(r.ok)                                    # safe mode really blocks changes
        g.security_action({"action": "safe_mode", "on": False})
        self.assertTrue(any(h["tool"] == "clipboard.set" for h in g.security_view()["history"]))
        with self.assertRaises(ValueError):
            g.security_action({"action": "quick", "area": "everything", "policy": "allow"})


class SettingsPage(PMCase):
    def test_new_settings_validate_persist_and_change_behaviour(self):
        import types
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g.setting({"key": "brain.ollama_url", "value": "http://192.168.1.20:11434/"})
        g.setting({"key": "brain.temperature", "value": 0.7})
        g.setting({"key": "notify.enabled", "value": False})
        for bad in ("ftp://x", "not a url", "javascript:alert(1)"):
            with self.assertRaises(ValueError):
                g.setting({"key": "brain.ollama_url", "value": bad})
        with self.assertRaises(ValueError):
            g.setting({"key": "brain.temperature", "value": 9})
        seen = []
        app.bus.subscribe(lambda ev: seen.append(ev) if ev.get("kind") == "notify" else None)
        app.notifier.send("t", "normal one")
        app.notifier._last = 0
        app.notifier.send("t", "critical one", "critical")
        self.assertEqual([e.get("message") for e in seen], ["critical one"])   # off means off (except critical)
        app.stop_services()
        from pacman_ai.app import PacMan
        app2 = PacMan()                                                      # "restart": a fresh process reading the same data folder
        self._apps.append(app2)
        self.assertEqual(app2.cfg.get("brain.ollama_url"), "http://192.168.1.20:11434")
        self.assertEqual(app2.cfg.get("brain.temperature"), 0.7)
        self.assertFalse(app2.cfg.get("notify.enabled"))


class SpeaksTypedReplies(PMCase):
    """Bug from the user's PC: 'I can't hear anything'. Typed replies were only spoken when the microphone side was running."""
    def test_reply_is_spoken_without_the_mic_and_stop_silences_it(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        self.script(app, [{"final": "Hello there, I can talk."}, {"final": "Second answer."}])
        said, hushed = [], []

        class FakeMouth:                                     # stands in for the Windows voice (labelled mock)
            def speak(self, text, follow=True):
                said.append(text)

            def is_busy(self):
                return True

            def shut_up(self):
                hushed.append(1)
        app._tts = FakeMouth()
        self.assertIs(app.mouth(), app._tts)
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g.send({"text": "say hi"})
        end = time.time() + 5
        while not said and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(said, ["Hello there, I can talk."])
        g.send({"text": "something else"})                  # a new message cuts the old speech off
        self.assertTrue(hushed)
        n = len(hushed)
        g.stop({})
        self.assertGreater(len(hushed), n)                    # Stop silences it too

    def test_mouth_is_a_real_speaker_when_voice_never_started(self):
        app = self.make_app()
        app.voice = None
        m = app.mouth()
        self.assertTrue(hasattr(m, "speak") and hasattr(m, "shut_up"))
        self.assertIs(app.mouth(), m)


class JobsAndSchedules(PMCase):
    def test_schedule_add_list_remove_and_result_reaches_chat(self):
        from pacman_ai.winapp.gui import GuiApi
        from base import AlwaysYes
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g.ctl.approver = AlwaysYes()                          # schedule.add is risk 2 (asks under 'balanced'); the user said yes
        r = g.schedule_action({"action": "add", "when": "every day at 8:00", "what": "give me the morning news"})
        self.assertIn("scheduled", r["message"])
        jobs = g.schedule_view()["jobs"]
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0]["repeats"])
        self.assertEqual(jobs[0]["what"], "give me the morning news")
        with self.assertRaises(ValueError):
            g.schedule_action({"action": "add", "when": "", "what": "x"})
        g.schedule_action({"action": "remove", "id": jobs[0]["id"]})
        self.assertEqual(g.schedule_view()["jobs"], [])
        seen = []
        app.bus.subscribe(lambda ev: seen.append(ev) if ev.get("kind") == "notify" else None)
        self.script(app, [{"final": "Here is the news summary."}])
        g.schedule_action({"action": "run_now", "what": "summarise the news"})
        end = time.time() + 10
        finished = lambda: any(m["who"] == "pacman" and "Finished: summarise the news" in m["text"] for m in g.transcript)
        while time.time() < end and not (finished() and seen):
            time.sleep(0.05)
        self.assertTrue(finished())
        self.assertTrue(seen and "done" in seen[-1].get("title", ""))    # a notification (and the phone, if paired)


class MicButton(PMCase):
    def test_listen_explains_why_when_the_mic_cannot_start(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g._start_voice = lambda: "voice not available"
        r = g.voice_action({"action": "listen"})
        self.assertFalse(r["ok"])
        self.assertIn("can't hear you", r["message"])

    def test_listen_opens_the_no_wake_word_window_when_running(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        calls = []

        class FakeVoice:                                       # labelled mock of the running voice loop
            _thread = types.SimpleNamespace(is_alive=lambda: True)

            def shut_up(self):
                calls.append("hush")

            def listen_now(self, secs):
                calls.append(("listen", secs))
        app.voice = FakeVoice()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        self.assertTrue(g.voice_action({"action": "listen"})["ok"])
        self.assertEqual(calls, ["hush", ("listen", 10)])


class MemoryPage(PMCase):
    def test_kinds_secrets_refused_edit_forget_and_survives_restart(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        g.memory_action({"action": "add", "text": "I like short answers", "kind": "preference"})
        mid = g.memory_action({"action": "add", "text": "Pakman project lives in C:\\code\\pacman", "kind": "project"})["id"]
        with self.assertRaises(ValueError):
            g.memory_action({"action": "add", "text": "x", "kind": "password"})
        with self.assertRaises(ValueError):
            g.memory_action({"action": "add", "text": "my api key is sk-ant-abcdefghijklmnopqrstuvwxyz0123456789", "kind": "fact"})
        kinds = {r["kind"] for r in g.memories()["items"]}
        self.assertEqual(kinds, {"preference", "project"})
        g.memory_action({"action": "edit", "id": mid, "text": "Pakman project lives in D:\\code\\pacman"})
        self.assertTrue(any("D:\\code" in r["text"] for r in g.memories()["items"]))
        app.stop_services()
        from pacman_ai.app import PacMan
        app2 = PacMan()
        self._apps.append(app2)
        g2 = GuiApi(app2, types.SimpleNamespace(), on_quit=lambda: None)
        items = g2.memories()["items"]
        self.assertTrue(any(r["text"] == "I like short answers" for r in items))       # memory persists after restart
        pid = next(r["id"] for r in items if r["kind"] == "preference")
        g2.memory_action({"action": "forget", "id": pid})
        self.assertFalse(any(r["text"] == "I like short answers" for r in g2.memories()["items"]))
        newest = next(r["id"] for r in g2.memories()["items"] if "D:\\code" in r["text"])
        g2.memory_action({"action": "forget", "id": newest})
        self.assertIsNone(app2.db.one("SELECT id FROM memories WHERE text LIKE '%C:\\code%'"))   # the old wording is gone too


class MemoryMap(PMCase):
    def test_graph_connects_memories_about_the_same_thing(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        for t in ("I live in Toronto", "Toronto weather is cold in December", "I like short answers"):
            app.memory.add(t, "fact")
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        d = g.memory_graph()
        label = {n["id"]: n["label"] for n in d["nodes"]}
        pairs = [{label[a], label[b]} for a, b in d["edges"]]
        self.assertIn({"I live in Toronto", "Toronto weather is cold in December"}, pairs)
        self.assertFalse(any("I like short answers" in p for p in pairs))


class ProjectsWorkspace(PMCase):
    def test_create_tasks_progress_blockers_folder_and_recent_files(self):
        import os
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        folder = os.path.join(self.home, "site")
        os.makedirs(os.path.join(folder, "node_modules"))
        open(os.path.join(folder, "index.html"), "w").write("<h1>hi</h1>")
        open(os.path.join(folder, "node_modules", "junk.js"), "w").write("x")
        with self.assertRaises(ValueError):
            g.project_action({"action": "add", "title": "x", "folder": os.path.join(self.home, "nope")})
        pid = g.project_action({"action": "add", "title": "Website", "folder": folder, "description": "my site"})["id"]
        t1 = g.project_action({"action": "task", "id": pid, "title": "write the home page"})["id"]
        g.project_action({"action": "task", "id": pid, "title": "deploy"})
        g.project_action({"action": "toggle", "id": pid, "task": t1})
        g.project_action({"action": "note", "id": pid, "text": "waiting for the domain", "blocker": True})
        p = g.projects_view()["projects"][0]
        self.assertEqual(p["title"], "Website")
        self.assertEqual([t["done"] for t in p["tasks"]], [True, False])
        self.assertTrue(any("BLOCKED" in b for b in p["blockers"]))
        self.assertEqual([r["path"] for r in p["recent"]], ["index.html"])      # node_modules skipped
        g.project_action({"action": "done", "id": pid})
        self.assertEqual(g.projects_view()["projects"][0]["status"], "done")
        g.project_action({"action": "drop", "id": pid})
        self.assertEqual(g.projects_view()["projects"], [])


class FilesBrowser(PMCase):
    def test_lists_folders_first_and_refuses_secret_places(self):
        import os
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        d = os.path.join(self.home, "work")
        os.makedirs(os.path.join(d, "zeta"))
        open(os.path.join(d, "alpha.txt"), "w").write("hi")
        open(os.path.join(d, ".hidden"), "w").write("x")
        v = g.files_view({"path": [d]})
        self.assertEqual([i["name"] for i in v["items"]], ["zeta", "alpha.txt"])
        self.assertEqual(v["items"][1]["size"], 2)
        with self.assertRaises(ValueError):
            g.files_view({"path": [os.path.join(self.home, "nope")]})
        os.makedirs(os.path.join(self.home, ".gnupg"), exist_ok=True)
        with self.assertRaises(ValueError):
            g.files_view({"path": [os.path.join(self.home, ".gnupg")]})
        code, body, _ = g.get("/api/app/files", {"path": [d]})
        self.assertEqual(code, 200)
