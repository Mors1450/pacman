import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from base import AlwaysYes, PMCase
from pacman_ai.computer import docs, mouse
from pacman_ai.intel.screen_agent import ScreenAgent, parse_action, png_size
from pacman_ai.core.agents import AgentDirector
from pacman_ai.computer.uitree import Element
from pacman_ai.security.approvals import ApprovalRequest
from pacman_ai.interface.hud import HudServer
from pacman_ai.computer.activity import Activity


def fake_png(w=200, h=100):
    d = Path(tempfile.mkdtemp()) / "s.png"
    d.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00")
    return str(d)


class FakeRouter:
    def __init__(self, replies, backend="anthropic"):
        self.replies, self.backend, self.calls = list(replies), backend, []

    def complete(self, messages, system, hint="", images=None, max_tokens=0, temperature=0, json_mode=False, local_only=False):
        self.local_only = local_only
        self.calls.append((messages[-1]["content"], system, images))
        r = self.replies.pop(0) if self.replies else {"action": "fail", "reason": "script ended"}
        return SimpleNamespace(text=r if isinstance(r, str) else json.dumps(r), backend=self.backend)


class ScreenshotsStayHome(PMCase):
    def test_desktop_control_asks_for_a_local_vision_model_by_default(self):
        app = self.make_app()
        ag, router, _done = make_agent(app, [{"action": "done", "summary": "ok"}])
        ag.run("open notepad", 3)
        self.assertTrue(router.local_only)                                        # default: whole-screen pictures stay on this PC
        app.cfg.set("screen_agent.local_only", False)
        ag2, router2, _d2 = make_agent(app, [{"action": "done", "summary": "ok"}])
        ag2.run("open notepad", 3)
        self.assertFalse(router2.local_only)

    def test_no_local_vision_model_gives_an_honest_local_message(self):
        app = self.make_app()
        ag, _router, _done = make_agent(app, [], backend="offline")
        self.assertIn("vision model on this PC", ag.run("open notepad", 3))


def make_agent(app, replies, title="Firefox", est=lambda: False, backend="anthropic", size=(400, 200), cancel_generation=lambda: 0):
    done = []
    router = FakeRouter(replies, backend)
    ag = ScreenAgent(app.cfg, router, lambda: fake_png(200, 100), lambda: size, lambda: title,
                     lambda tool, args: (done.append((tool, args)) or (True, "ok")), est, sleep=lambda s: None,
                     cancel_generation=cancel_generation)
    return ag, router, done


class FakeUser32:
    """Labelled mock of user32: a 2-monitor desktop (one left of the primary). The real calls are exercised by the Windows CI e2e."""
    def __init__(self):
        self.calls = []

    def GetSystemMetrics(self, i):
        return {76: -1280, 77: 0, 78: 3200, 79: 1080}[i]

    def SetCursorPos(self, x, y):
        self.calls.append(("pos", x, y))

    def mouse_event(self, flags, *a):
        self.calls.append(("ev", flags) if not any(a[:3]) else ("ev", flags) + a[:3])


class MouseTools(unittest.TestCase):
    def test_bounds_and_buttons_validated_before_running(self):
        u = FakeUser32()
        orig, orig_guard = mouse._u32, mouse._guard
        mouse._u32 = lambda: u
        guarded = []
        mouse._guard = lambda x, y, what: guarded.append((x, y, what))      # FAKE per-app check (the real one is test_apppolicy)
        try:
            self.assertIn("clicked left", mouse.click(10, 20))
            self.assertEqual(guarded, [(10, 20, "click")])                    # checked before anything was sent
            self.assertEqual(u.calls[:3], [("pos", 10, 20), ("ev", 0x2), ("ev", 0x4)])
            self.assertIn("clicked left", mouse.click(-1000, 20))             # second monitor left of the primary is on screen
            self.assertIn("double-clicked right", mouse.click(10, 20, button=3, double=True))
            self.assertEqual(mouse.screen_origin(), (-1280, 0))
            n = len(u.calls)
            with self.assertRaises(ValueError):
                mouse.click(9999, 5)                                           # off screen: nothing is sent to Windows
            with self.assertRaises(ValueError):
                mouse.click(5, 5, button=9)
            with self.assertRaises(ValueError):
                mouse.scroll("sideways")
            self.assertEqual(len(u.calls), n)
            self.assertIn("scrolled down 30", mouse.scroll("down", 500))
            self.assertEqual(u.calls[-1], ("ev", 0x800, 0, 0, (-120 * 30) & 0xFFFFFFFF))
        finally:
            mouse._u32, mouse._guard = orig, orig_guard


class ScreenAgentLoop(PMCase):
    def test_parse_action(self):
        self.assertEqual(parse_action('ok {"action": "click", "x": 1, "y": 2}')["action"], "click")
        self.assertIsNone(parse_action('{"action": "rm -rf"}'))
        self.assertIsNone(parse_action("nope"))
        self.assertEqual(png_size(fake_png(321, 123)), (321, 123))

    def test_screen_session_publishes_start_progress_and_finish(self):
        app = self.make_app()
        agent, _, _ = make_agent(app, [{"action": "click", "x": 25, "y": 20}, {"action": "done", "summary": "finished"}])
        class Bus:
            def __init__(self):
                self.events = []
            def publish(self, kind, **data):
                self.events.append((kind, data))
        class Audit:
            def __init__(self):
                self.events = []
            def log(self, kind, **data):
                self.events.append((kind, data))
        bus, audit = Bus(), Audit()
        agent.bus, agent.audit = bus, audit
        agent.authorize_action = lambda label: True

        self.assertIn("Done", agent.run("open the requested app"))
        session = [data for kind, data in bus.events if kind == "screen_session"]
        self.assertEqual(len(session), 2)
        self.assertTrue(session[0]["active"])
        self.assertFalse(session[1]["active"])
        self.assertEqual(session[1]["state"], "completed")
        self.assertEqual(session[1]["goal"], "open the requested app")
        steps = [data for kind, data in bus.events if kind == "screen_step"]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["action"], "click")
        self.assertTrue(steps[0]["ok"])
        self.assertEqual(steps[0]["label"], "Unlabeled control at (50, 40)")
        self.assertGreaterEqual(session[1]["elapsed"], 0)
        self.assertEqual([kind for kind, _ in audit.events],
                         ["screen_session_started", "screen_session_finished"])

    def test_task_trust_is_exact_expiring_and_revocable(self):
        app = self.make_app()
        req = ApprovalRequest(tool="screen.agent", summary="operate desktop", level=3,
                              reason="user approved", args={"goal": "Open Chrome and search for cats"})
        req.id = 9917
        ev = __import__("threading").Event()
        with app.broker._lock:
            app.broker._pending[req.id] = (req, ev)
        self.assertTrue(app.broker.resolve(req.id, True, remember=True))
        self.assertTrue(app.broker.task_trusted("  Open Chrome   and search for cats "))
        self.assertFalse(app.broker.task_trusted("Open Chrome and search for dogs"))
        self.assertEqual(app.broker.revoke_task_trust("Open Chrome and search for cats"), 1)
        self.assertFalse(app.broker.task_trusted("Open Chrome and search for cats"))

    def test_task_trust_skips_routine_stepup_but_not_destructive_actions(self):
        app = self.make_app()
        req = ApprovalRequest(tool="screen.agent", summary="operate desktop", level=3,
                              reason="user approved", args={"goal": "Send this prepared message"})
        req.id = 9918
        ev = __import__("threading").Event()
        with app.broker._lock:
            app.broker._pending[req.id] = (req, ev)
        self.assertTrue(app.broker.resolve(req.id, True, remember=True))
        app._active_screen_goal = "Send this prepared message"
        calls = []
        app.broker.request = lambda request: (calls.append(request) or False)
        self.assertTrue(app._screen_confirm_action("Send message"))
        self.assertEqual(calls, [])
        self.assertFalse(app._screen_confirm_action("Delete account permanently"))
        self.assertFalse(app._screen_confirm_action("Book a paid reservation"))
        self.assertEqual(len(calls), 2)
        # trust covers what the goal asked for, not other outward actions, and never an unlabeled control
        self.assertFalse(app._screen_confirm_action("Post to everyone"))
        self.assertFalse(app._screen_confirm_action(""))
        self.assertTrue(app._screen_confirm_action("Next"))
        self.assertEqual(len(calls), 4)

    def test_explicit_natural_language_grants_and_revokes_desktop_task_trust(self):
        app = self.make_app()
        req = ApprovalRequest(tool="screen.agent", summary="operate desktop", level=3,
                              reason="user approval", args={"goal": "Open Chrome and search"})
        req.id = 9921
        ev = __import__("threading").Event()
        with app.broker._lock:
            app.broker._pending[req.id] = (req, ev)
        answer = app._screen_consent_command("you don't need to ask me for this task")
        self.assertIn("30 minutes", answer)
        self.assertTrue(app.broker.task_trusted("Open Chrome and search"))
        with app.broker._lock:
            app.broker._pending.pop(req.id, None)  # the waiting request thread normally removes this after resolve()
        app._active_screen_goal = "Open Chrome and search"
        answer = app._screen_consent_command("ask me again")
        self.assertIn("ask again", answer)
        self.assertFalse(app.broker.task_trusted("Open Chrome and search"))

        req2 = ApprovalRequest(tool="screen.agent", summary="operate desktop", level=3,
                               reason="user approval", args={"goal": "Open Notepad"})
        req2.id = 9923
        ev2 = __import__("threading").Event()
        with app.broker._lock:
            app.broker._pending[req2.id] = (req2, ev2)
        answer = app._screen_consent_command("don't ask me again for this task")
        self.assertIn("30 minutes", answer)
        self.assertTrue(app.broker.task_trusted("Open Notepad"))

    def test_explicit_consent_during_active_task_resolves_routine_stepup(self):
        app = self.make_app()
        app._active_screen_goal = "Send this prepared message"
        req = ApprovalRequest(tool="screen.ui_action", summary="Pakman wants to click 'Send message'",
                              level=3, reason="external action", source="screen_agent")
        req.id = 9922
        ev = __import__("threading").Event()
        with app.broker._lock:
            app.broker._pending[req.id] = (req, ev)
        answer = app._screen_consent_command("you don't need to ask me again for this")
        self.assertIn("routine approvals", answer)
        self.assertTrue(app.broker.task_trusted("Send this prepared message"))
        self.assertTrue(req.result)

    def test_task_trust_expires(self):
        app = self.make_app()
        req = ApprovalRequest(tool="screen.agent", summary="operate desktop", level=3,
                              reason="user approved", args={"goal": "Open Settings"})
        req.id = 9919
        ev = __import__("threading").Event()
        with app.broker._lock:
            app.broker._pending[req.id] = (req, ev)
        self.assertTrue(app.broker.resolve(req.id, True, remember=True))
        key = app.broker._task_key("Open Settings")
        with app.broker._lock:
            app.broker._task_trust[key] = 0
        self.assertFalse(app.broker.task_trusted("Open Settings"))

    def test_emergency_stop_revokes_desktop_task_trust(self):
        app = self.make_app()
        req = ApprovalRequest(tool="screen.agent", summary="operate desktop", level=3,
                              reason="user approved", args={"goal": "Open Chrome"})
        req.id = 9920
        ev = __import__("threading").Event()
        with app.broker._lock:
            app.broker._pending[req.id] = (req, ev)
        self.assertTrue(app.broker.resolve(req.id, True, remember=True))
        self.assertTrue(app.broker.task_trusted("Open Chrome"))
        app.guardian.emergency_stop("test")
        self.assertFalse(app.broker.task_trusted("Open Chrome"))

    def test_hud_reports_live_operator_task_and_step(self):
        app = self.make_app()
        app.bus.publish("screen_session", active=True, goal="Open Chrome and search")
        app.bus.publish("screen_step", step=2, action="click", label="Search box", ok=True, window="Chrome")
        hud = object.__new__(HudServer)
        hud.app = app
        report = hud._operator_status()
        self.assertIn("ACTIVE", report)
        self.assertIn("Open Chrome and search", report)
        self.assertIn("Step 2: click", report)
        self.assertIn("Search box", report)
        app.cfg.set("activity.enabled", True)
        app.bus.publish("desktop_context", app="private", title="(private window)")
        observed = hud._desktop_context_status()
        self.assertIn("ON — private app", observed)
        self.assertIn("no screenshots", observed)


    def test_proactive_desktop_suggestions_are_local_only_and_never_execute(self):
        app = self.make_app()
        class Router:
            def __init__(self):
                self.kwargs = None
            def complete(self, messages, system, **kwargs):
                self.kwargs = kwargs
                self.messages = messages
                return SimpleNamespace(text="I can help organize the open project files.", backend="ollama")
        router = Router()
        app.router = router
        notices = []
        app.notifier.send = lambda *args: notices.append(args)
        app._suggest_from_desktop_context("Code", "project.py - Visual Studio Code")
        self.assertTrue(router.kwargs["local_only"])
        self.assertIn("Foreground app: Code", router.messages[0]["content"])
        self.assertEqual(len(notices), 1)
        self.assertEqual(app.bus.recent(1, ("autonomy_suggestion",))[0]["app"], "Code")

    def test_opt_in_activity_publishes_only_redacted_context_changes(self):
        app = self.make_app()
        app.cfg.set("activity.enabled", True)
        title = ["Notepad - notes.txt"]
        changes = []
        activity = Activity(app.db, app.cfg, window=lambda: title[0], app_name=lambda: "Notepad",
                            idle=lambda: 0, estopped=lambda: False,
                            on_change=lambda app_name, window_title: changes.append((app_name, window_title)))
        self.assertTrue(activity.sample())
        self.assertTrue(activity.sample())
        title[0] = "Bank - account login"
        self.assertTrue(activity.sample())
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0], ("Notepad", "Notepad - notes.txt"))
        self.assertEqual(changes[1][1], "(private window)")
        self.assertNotIn("account", changes[1][1])

    def test_clicks_are_scaled_and_task_finishes(self):
        app = self.make_app()
        ag, router, done = make_agent(app, [{"action": "click", "x": 50, "y": 20}, {"action": "type", "text": "hello"}, {"action": "done", "summary": "opened it"}])
        ag.authorize_action = lambda label: True
        out = ag.run("open the thing")
        self.assertTrue(done[0][1].pop("_screen_approved", False))  # test executor simulates the app wrapper's approval hand-off
        self.assertEqual(done[0], ("mouse.click", {"x": 100, "y": 40, "button": 1, "double": False}))   # screenshot 200px -> screen 400px
        self.assertEqual(done[1][0], "app.type")
        self.assertIn("opened it", out)
        self.assertIn("DATA", router.calls[0][1])                       # injection warning is in the prompt
        self.assertTrue(router.calls[0][2])                             # screenshot was attached

    def test_refuses_to_type_into_terminals(self):
        app = self.make_app()
        ag, _, done = make_agent(app, [{"action": "type", "text": "sudo rm -rf /"}, {"action": "key", "combo": "Return"}, {"action": "done", "summary": "x"}], title="root@kali: ~ - Terminal")
        out = ag.run("do stuff")
        self.assertEqual(done, [])
        self.assertIn("terminal", out.lower())
        ag2, _, done2 = make_agent(app, [{"action": "click", "x": 1, "y": 1}, {"action": "done", "summary": "ok"}], title="root@kali: ~ - Terminal")
        ag2.authorize_action = lambda label: True
        ag2.run("click only")
        self.assertEqual(len(done2), 1)                                  # clicking is still fine

    def test_needs_vision_model_stops_on_estop_and_step_limit(self):
        app = self.make_app()
        ag, _, done = make_agent(app, [], backend="offline")
        self.assertIn("vision model", ag.run("x"))
        ag, _, done = make_agent(app, [{"action": "click", "x": 1, "y": 1}] * 50, est=lambda: True)
        self.assertIn("emergency stop", ag.run("x"))
        self.assertEqual(done, [])
        ag, _, done = make_agent(app, [{"action": "click", "x": 1, "y": 1}] * 50)
        ag.authorize_action = lambda label: True
        self.assertIn("Stopped after 3 steps", ag.run("x", max_steps=3))
        self.assertEqual(len(done), 3)

    def test_wiring_always_asks_the_user_and_inner_actions_are_guarded(self):
        app = self.make_app()
        app.cfg.set("security.autonomy", "autonomous")
        self.assertEqual(app.guardian.check(app.registry.get("screen.agent"), {"goal": "x"}).verdict, "ask")   # HIGH: always asks
        ok, out = app._screen_exec("fs.delete", {"path": "/tmp/nothing-here"})                                # HIGH inside the agent: refused
        self.assertFalse(ok)
        app.guardian.emergency_stop("t")
        ok, out = app._screen_exec("mouse.position", {})
        self.assertFalse(ok)
        self.assertTrue(app.registry.get("screen.read").untrusted)
        self.assertTrue(app.registry.get("vision.look").untrusted)


class DocReading(PMCase):
    def test_docx_pptx_text_and_unknown(self):
        d = Path(self.home)
        w = d / "hw.docx"
        with zipfile.ZipFile(w, "w") as z:
            z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Problem 1: solve x&amp;y</w:t></w:r></w:p><w:p><w:r><w:t>Due Friday</w:t></w:r></w:p></w:document>")
        out = docs.read(str(w))
        self.assertIn("Problem 1: solve x&y", out)
        self.assertIn("Due Friday", out)
        p = d / "s.pptx"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("ppt/slides/slide2.xml", "<a:p><a:t>second</a:t></a:p>")
            z.writestr("ppt/slides/slide1.xml", "<a:p><a:t>first</a:t></a:p>")
        t = docs.read(str(p))
        self.assertLess(t.index("first"), t.index("second"))
        (d / "n.txt").write_text("x" * 50, encoding="utf-8")
        self.assertIn("truncated", docs.read(str(d / "n.txt"), max_chars=10))
        (d / "a.exe").write_bytes(b"MZ")
        with self.assertRaises(ValueError):
            docs.read(str(d / "a.exe"))
        r = self.make_app().registry.call("doc.read", {"path": str(w)}, __import__("pacman_ai.ext.registry", fromlist=["CallContext"]).CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok and r.untrusted)



class AdvancedScreenAgent(PMCase):
    def test_specialist_director_selects_screen_and_music_operators(self):
        director = AgentDirector()
        self.assertEqual(director.select("Take control of my desktop and open Chrome").id, "screen_operator")
        self.assertEqual(director.select("play Blinding Lights by The Weeknd").id, "music_operator")
        self.assertNotEqual(director.select("play Minecraft").id, "music_operator")

    def test_delegated_end_to_end_requests_select_execution_first_mission_operator(self):
        director = AgentDirector()
        choice = director.select("do everything for me from start to finish")
        self.assertEqual(choice.id, "mission_operator")
        self.assertTrue(choice.force_model)
        self.assertIn("EXECUTE", choice.instructions)
        self.assertIn("verify", choice.instructions.lower())
        self.assertIn("Guardian", choice.instructions)
        self.assertEqual(director.select("run a mission to finish this project").id, "mission_operator")
        self.assertEqual(director.select("plan a project roadmap").id, "planner")
        self.assertEqual(director.select("handle everything and build a website with music").id, "mission_operator")
        self.assertEqual(director.select("debug this Python function").id, "software_engineer")
        self.assertEqual(director.select("handle everything and build a website with music").id, "mission_operator")
        self.assertEqual(director.select("debug this Python function").id, "software_engineer")

    def test_advanced_screen_actions_route_to_the_real_tool_catalog(self):
        cases = [
            ({"action": "open_app", "name": "Spotify"}, "app.open"),
            ({"action": "open_url", "url": "https://example.com"}, "browser.open"),
            ({"action": "open_path", "path": "Documents"}, "app.open_path"),
            ({"action": "close_window", "title": "Notepad"}, "app.close"),
            ({"action": "run_command", "command": "python --version"}, "terminal.run"),
            ({"action": "focus_window", "title": "Chrome"}, "app.focus"),
            ({"action": "arrange_window", "window_action": "left", "title": "Chrome"}, "window.arrange"),
            ({"action": "open_settings", "page": "sound"}, "system.settings"),
            ({"action": "media", "command": "next"}, "media.control"),
            ({"action": "volume", "command": "set", "level": 42}, "system.volume"),
            ({"action": "browser_go", "url": "https://example.com"}, "browser.go"),
            ({"action": "browser_controls", "kind": "links"}, "browser.controls"),
            ({"action": "browser_click", "n": 2}, "browser.click"),
            ({"action": "browser_type", "n": 3, "text": "query"}, "browser.type"),
            ({"action": "browser_enter"}, "browser.enter"),
            ({"action": "browser_back"}, "browser.back"),
        ]
        for action, expected in cases:
            with self.subTest(action=action):
                app = self.make_app()
                agent, router, calls = make_agent(app, [action, {"action": "done", "summary": "verified"}])
                out = agent.run("complete a desktop task", max_steps=2)
                self.assertIn("verified", out)
                self.assertEqual(calls[0][0], expected)

    def test_browser_control_results_are_returned_to_the_next_reasoning_turn(self):
        app = self.make_app()
        agent, router, calls = make_agent(
            app,
            [{"action": "browser_controls", "kind": "links"}, {"action": "done", "summary": "selected the right link"}],
        )
        agent.execute = lambda tool, args: (True, "[1] link: Home\\n[2] button: Continue")
        agent.run("inspect this browser page", max_steps=2)
        self.assertIn("[1] link: Home", router.calls[1][0])
        self.assertIn("[2] button: Continue", router.calls[1][0])



    def test_coordinate_click_uses_the_accessible_label_for_step_up_approval(self):
        app = self.make_app()
        agent, router, calls = make_agent(app, [{"action": "click", "x": 50, "y": 20}])
        submit = Element(8, "push button", "Submit", 80, 25, 40, 30)
        agent.tree = lambda screen: [submit]
        out = agent.run("click the button", max_steps=2)
        self.assertIn("separate approval was not granted", out)
        self.assertEqual(calls, [])

    def test_explicit_step_up_approval_is_carried_into_one_guarded_action(self):
        app = self.make_app()
        agent, router, calls = make_agent(app, [{"action": "click", "x": 50, "y": 20}])
        submit = Element(8, "push button", "Submit", 80, 25, 40, 30)
        agent.tree = lambda screen: [submit]
        approvals = []
        agent.authorize_action = lambda label: approvals.append(label) or True
        agent.run("click Submit", max_steps=1)
        self.assertEqual(approvals, ["Submit"])
        self.assertEqual(calls[0][0], "mouse.click")
        self.assertTrue(calls[0][1].pop("_screen_approved", False))
        self.assertNotIn("_screen_approved", calls[0][1])

    def test_model_reason_cannot_downgrade_an_unlabeled_coordinate_click(self):
        app = self.make_app()
        agent, router, calls = make_agent(
            app, [{"action": "click", "x": 50, "y": 20, "why": "harmless button"}]
        )
        agent.tree = lambda screen: []
        approvals = []
        agent.authorize_action = lambda label: approvals.append(label) or False
        out = agent.run("click the harmless button", max_steps=1)
        self.assertIn("separate approval was not granted", out)
        self.assertEqual(approvals, ["Unlabeled control at (100, 40)"])
        self.assertEqual(calls, [])

    def test_accessible_buttons_use_native_windows_uia_patterns(self):
        import os
        app = self.make_app()
        agent, router, calls = make_agent(app, [{"action": "click_element", "id": 7}, {"action": "done", "summary": "saved"}])
        button = Element(7, "push button", "Save", 10, 20, 80, 30)
        agent.tree = lambda screen: [button]
        agent.authorize_action = lambda label: True
        agent.run("click the Save button", max_steps=2)
        self.assertEqual(calls[0][0], "ui.invoke")                           # native UI Automation pattern, not a pixel click


    def test_user_stop_cancels_the_screen_action_loop(self):
        app = self.make_app()
        generation = [0]
        agent, router, calls = make_agent(
            app,
            [{"action": "click", "x": 15, "y": 15}] * 5,
            cancel_generation=lambda: generation[0],
        )
        agent.authorize_action = lambda label: True
        original = agent.execute
        def execute(tool, args):
            result = original(tool, args)
            generation[0] += 1
            return result
        agent.execute = execute
        out = agent.run("click several things", max_steps=5)
        self.assertIn("Stopped by user", out)
        self.assertEqual(len(calls), 1)


    def test_user_stop_while_model_is_thinking_prevents_the_next_action(self):
        app = self.make_app()
        generation = [0]
        agent, router, calls = make_agent(
            app,
            [{"action": "click", "x": 15, "y": 15}],
            cancel_generation=lambda: generation[0],
        )
        original_complete = router.complete
        def complete(*args, **kwargs):
            result = original_complete(*args, **kwargs)
            generation[0] += 1
            return result
        router.complete = complete
        out = agent.run("click a button", max_steps=5)
        self.assertIn("Stopped by user", out)
        self.assertEqual(calls, [])

    def test_screen_agent_refuses_to_type_into_sensitive_accessibility_fields(self):
        app = self.make_app()
        agent, router, calls = make_agent(app, [{"action": "type", "text": "not-a-real-password"}])
        password = Element(1, "password text", "Password", 0, 0, 100, 20, flags={"focused"})
        agent.tree = lambda screen: [password]
        out = agent.run("fill the form", max_steps=2)
        self.assertIn("Stopped before typing", out)
        self.assertEqual(calls, [])



if __name__ == "__main__":
    unittest.main()
