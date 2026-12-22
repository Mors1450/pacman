"""Contextual memory (owner priority): recall our earlier conversations, 'forget that', 'remember this', personal facts.
Measured before: 'what did we talk about yesterday' went to lecture notes; 'remember this' saved the word 'this';
'forget that' / 'pick up where we left off' / "what's my name" weren't understood; "what's my ip" ran the Linux 'hostname -I'.
Real transcript file, memory store, registry and parser."""
import json
import time
from datetime import datetime, timedelta

from base import PMCase
from pacman_ai import paths
from pacman_ai.core import convorecall, offline


class Recall(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        now = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0)
        self.now = now.timestamp()
        y = (now - timedelta(days=1)).timestamp()
        convs = [
            {"id": "c1", "title": "Budget", "messages": [
                {"who": "you", "text": "help me plan the budget for the school trip", "ts": y},
                {"who": "pacman", "text": "Sure - train tickets are about 40 each.", "ts": y + 60}]},
            {"id": "c2", "title": "Today", "messages": [
                {"who": "you", "text": "open notepad", "ts": self.now - 3600},
                {"who": "pacman", "text": "Opened Notepad.", "ts": self.now - 3590}]}]
        (paths.home() / "conversations.json").write_text(json.dumps({"active": "c2", "convs": convs}), encoding="utf-8")

    def test_yesterday_today_and_by_words(self):
        y = convorecall.recall(when="yesterday", now=self.now)
        self.assertIn("school trip", y)
        self.assertNotIn("notepad", y)
        self.assertIn("open notepad", convorecall.recall(when="today", who="you", now=self.now))
        self.assertNotIn("Opened Notepad", convorecall.recall(when="today", who="you", now=self.now))
        self.assertIn("train tickets", convorecall.recall("budget trip", now=self.now))
        self.assertIn("don't find anything", convorecall.recall("spaceship", now=self.now))

    def test_pick_up_where_we_left_off(self):
        out = convorecall.last_session(now=self.now)
        self.assertIn("Today", out)
        self.assertIn("Opened Notepad", out)

    def test_a_damaged_transcript_is_not_fatal(self):
        (paths.home() / "conversations.json").write_text("{not json", encoding="utf-8")
        self.assertIn("don't find anything", convorecall.recall(now=self.now))

    def test_phrases_route_to_the_right_tools(self):
        self.assertEqual(offline.intent("what did we talk about yesterday"), {"tool": "chat.recall", "args": {"when": "yesterday"}})
        self.assertEqual(offline.intent("what did I ask you to do earlier")["args"]["who"], "you")
        self.assertEqual(offline.intent("pick up where we left off")["tool"], "chat.last_session")
        self.assertEqual(offline.intent("forget that")["tool"], "memory.forget_last")
        self.assertEqual(offline.intent("what's my name"), {"tool": "memory.search", "args": {"query": "my name"}})
        self.assertEqual(offline.intent("what's my battery")["tool"], "system.info")         # specific rules still win
        for q in ("what's my homework", "what's my disk space", "what is my gpu", "what's my wifi password"):
            self.assertNotEqual((offline.intent(q) or {}).get("tool"), "memory.search", q)    # not personal facts: not stolen
        self.assertEqual(offline.intent("what's my dog's name")["tool"], "memory.search")
        self.assertEqual(offline.intent("what's my ip")["tool"], "net.ip")
        self.assertIn("Your PC", self.app.registry.get("net.ip").fn())


class RememberAndForget(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.add = self.app.registry.get("memory.add").fn
        self.forget_last = self.app.registry.get("memory.forget_last").fn

    def test_remember_this_asks_what(self):
        self.assertIn("What should I remember", self.add("this"))
        self.assertEqual(self.app.memory.recent(5), [])
        self.assertIn("remembered", self.add("my locker code is on the fridge"))

    def test_forget_that_removes_only_a_memory_saved_just_now(self):
        self.add("my bus leaves at 8")
        out = self.forget_last()
        self.assertIn("my bus leaves at 8", out)
        self.assertEqual(self.app.memory.recent(5), [])
        mid = self.app.memory.add("old fact")
        self.app.db.run("UPDATE memories SET ts=? WHERE id=?", (time.time() - 3600, mid))
        self.assertIn("haven't saved anything", self.forget_last())
        self.assertEqual(len(self.app.memory.recent(5)), 1)                                  # an older memory is never guessed


class Listening(PMCase):
    """'start listening' used to launch an app called 'listening'. The microphone goes ON only from the user's own words."""

    def test_routes(self):
        self.assertEqual(offline.intent("start listening"), {"tool": "voice.listen", "args": {"on": "true"}})
        self.assertEqual(offline.intent("stop listening")["args"], {"on": "false"})
        self.assertEqual(offline.intent("mute yourself"), {"tool": "voice.quiet", "args": {"on": "true"}})

    def test_a_model_cannot_turn_the_microphone_on(self):
        from pacman_ai.core import orchestrator
        app = self.make_app()
        started = []
        app.start_voice = lambda: started.append(1) or "listening"           # recorder: no real microphone in tests
        orchestrator._set_turn("what's the weather", "user")
        self.assertIn("only turn the microphone on when you ask", app.registry.get("voice.listen").fn(on="true"))
        self.assertEqual(started, [])
        orchestrator._set_turn("start listening", "user")
        self.assertEqual(app.registry.get("voice.listen").fn(on="true"), "listening")
        self.assertEqual(started, [1])


class MessagePhrases(PMCase):
    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("message sam on whatsapp saying hi")["args"], {"to": "sam", "text": "hi", "via": "whatsapp"})   # was text "on whatsapp saying hi"
        self.assertEqual(i("text sam on signal: running late")["args"], {"to": "sam", "text": "running late", "via": "signal"})
        self.assertEqual(i("text mom that i'm on my way")["args"]["text"], "i'm on my way")
        self.assertEqual(i("read my unread emails")["tool"], "mail.unread")
        self.assertEqual(i("what reminders do i have")["tool"], "reminder.list")
        self.assertEqual(i("what's my next meeting")["tool"], "calendar.upcoming")
        self.assertEqual(i("set an alarm for 7am")["args"], {"when": "at 7am", "text": "Alarm"})
