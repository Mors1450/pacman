"""v3.14: streaming speech, stop/cancel, customers & deals, weekly digest."""
import http.server
import json
import threading
import time
import unittest

from base import PMCase, AlwaysYes
from pacman_ai.core import digest, offline
from pacman_ai.core.streaming import FinalExtractor, SentenceSplitter, Stream, ThinkFilter
from pacman_ai.intel import crm as crmmod


class Splitting(unittest.TestCase):
    def test_sentences_and_abbreviations(self):
        sp = SentenceSplitter()
        out = sp.feed("Hello there. Dr. Smith said 3.5 is fine! And ")
        self.assertEqual(out, ["Hello there. Dr. Smith said 3.5 is fine!"])
        self.assertEqual(sp.feed("then more? Yes"), ["And then more?"])
        self.assertEqual(sp.flush(), ["Yes"])

    def test_chunked_one_char_at_a_time_gives_same_result(self):
        text = "First sentence here. Second one is here too! Third?"
        sp, got = SentenceSplitter(), []
        for ch in text:
            got += sp.feed(ch)
        got += sp.flush()
        self.assertEqual(got, ["First sentence here.", "Second one is here too!", "Third?"])

    def test_short_fragments_are_merged(self):
        sp = SentenceSplitter(min_chars=14)
        self.assertEqual(sp.feed("Ok. Sure. That works for me. "), ["Ok. Sure. That works for me."])

    def test_newlines_split(self):
        sp = SentenceSplitter()
        self.assertEqual(sp.feed("- first item here\n- second item here\n"), ["- first item here", "- second item here"])

    def test_think_filter_across_chunks(self):
        t = ThinkFilter()
        out = "".join(t.feed(c) for c in "<think>secret reasoning</think>The answer is 4.") + t.flush()
        self.assertEqual(out, "The answer is 4.")
        t2 = ThinkFilter()
        self.assertEqual(t2.feed("a < b and c") + t2.flush(), "a < b and c")

    def test_final_extractor_decodes_escapes_incrementally(self):
        f, out = FinalExtractor(), ""
        for ch in '{"thought": "x", "final": "Line one.\\nSay \\"hi\\" \\u00e9 ok", "z": 1}':
            out += f.feed(ch)
        self.assertEqual(out, 'Line one.\nSay "hi" é ok')
        self.assertTrue(f.done)

    def test_final_extractor_ignores_tool_calls(self):
        f = FinalExtractor()
        self.assertEqual(f.feed('{"tool": "system.time", "args": {"a": "final"}, "say": "checking"}'), "")


class StreamLogic(unittest.TestCase):
    def mk(self, **kw):
        said = []
        return Stream(said.append, **kw), said

    def test_plain_mode_speaks_sentences_as_they_complete(self):
        st, said = self.mk()
        st.begin_call("plain")
        for piece in ("Sure thing. I opened ", "the file for you. It has ", "three pages."):
            st.token(piece)
        self.assertEqual(said, ["Sure thing. I opened the file for you."])
        st.commit()
        self.assertEqual(said[-1], "It has three pages.")

    def test_json_mode_never_speaks_json(self):
        st, said = self.mk()
        st.begin_call("json")
        for piece in ('{"fin', 'al": "It is sunny today. ', 'Bring a hat."}'):
            st.token(piece)
        st.commit()
        self.assertEqual(said, ["It is sunny today.", "Bring a hat."])

    def test_plain_reply_that_is_secretly_json(self):
        st, said = self.mk()
        st.begin_call("plain")
        st.token('{"final": "All done now. Anything else?"}')
        st.commit()
        self.assertEqual(said, ["All done now. Anything else?"])

    def test_tool_call_drops_pending_text(self):
        st, said = self.mk()
        st.begin_call("plain")
        st.token("Let me check that for")
        st.token("", tool_call=True)
        st.commit()
        st.discard()
        self.assertEqual(said, [])

    def test_disabled_after_a_failed_step(self):
        st, said = self.mk()
        st.enabled = False
        st.begin_call("plain")
        st.token("This should not be spoken yet. Really.")
        st.commit()
        self.assertEqual(said, [])

    def test_cap_matches_normal_speech_cap(self):
        st, said = self.mk(max_chars=40)
        st.begin_call("plain")
        st.token("This is the first sentence. This is the second sentence. And a third one here. ")
        st.commit()
        self.assertEqual(said, ["This is the first sentence."])
        self.assertTrue(st.capped)

    def test_cancelled_stream_is_silent(self):
        flag = {"c": False}
        st, said = self.mk(cancelled=lambda: flag["c"])
        st.begin_call("plain")
        flag["c"] = True
        st.token("Anything said after stop is dropped. Really.")
        st.commit()
        self.assertEqual(said, [])

    def test_think_text_is_never_spoken(self):
        st, said = self.mk()
        st.begin_call("plain")
        st.token("<think>this is private reasoning that goes on. And on.</think>The real answer is here. Done.")
        st.commit()
        self.assertEqual(said, ["The real answer is here.", "Done."])

    def test_finish_speaks_only_the_rest(self):
        st, said = self.mk()
        st.begin_call("plain")
        st.token("Sure thing. I opened the file for you. ")
        rest, ended = [], []
        st.finish("Sure thing. I opened the file for you. It has three pages.", rest.append, lambda: ended.append(1))
        self.assertEqual(rest, ["It has three pages."])
        self.assertEqual(ended, [])

    def test_finish_when_everything_was_streamed(self):
        st, said = self.mk()
        st.begin_call("plain")
        st.token("All of it was already said. ")
        st.commit()
        rest, ended = [], []
        st.finish("All of it was already said.", rest.append, lambda: ended.append(1))
        self.assertEqual((rest, ended), ([], [1]))

    def test_finish_with_nothing_streamed_speaks_everything(self):
        st, said = self.mk()
        rest = []
        st.finish("Fast path answer.", rest.append, lambda: None)
        self.assertEqual(rest, ["Fast path answer."])

    def test_finish_does_not_repeat_when_text_diverges(self):
        st, said = self.mk()
        st.begin_call("plain")
        st.token("The model said this first. ")
        rest, ended = [], []
        st.finish("Something totally different now.", rest.append, lambda: ended.append(1))
        self.assertEqual(rest, [])
        self.assertEqual(ended, [1])


class QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):          # a client hanging up mid-stream (stop!) is normal here
        pass


class FakeOllama(http.server.BaseHTTPRequestHandler):
    script = []
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.seen.append(body)
        if self.path.endswith("/api/tags"):
            return
        reply = FakeOllama.script.pop(0) if FakeOllama.script else {"content": '{"final": "(done)"}'}
        if body.get("stream") is False:                      # like the real server: one JSON object when streaming is off
            data = json.dumps({"message": {"role": "assistant", "content": "".join(reply.get("pieces", [reply.get("content", "")])),
                                           "tool_calls": reply.get("tool_calls", [])}, "done": True}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for piece in reply.get("pieces", [reply.get("content", "")]):
            line = {"message": {"role": "assistant", "content": piece}, "done": False}
            self.wfile.write((json.dumps(line) + "\n").encode())
            self.wfile.flush()
            time.sleep(reply.get("delay", 0))
        if reply.get("tool_calls"):
            self.wfile.write((json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": reply["tool_calls"]}, "done": False}) + "\n").encode())
        self.wfile.write((json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}) + "\n").encode())

    def do_GET(self):
        data = json.dumps({"models": [{"name": "llama3.1:8b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class EndToEnd(PMCase):
    def setUp(self):
        super().setUp()
        FakeOllama.script, FakeOllama.seen = [], []
        self.srv = QuietServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.app = self.make_app()
        self.app.cfg.set("brain.ollama_url", f"http://127.0.0.1:{self.srv.server_address[1]}")
        self.app.cfg.set("brain.ollama_model", "llama3.1:8b")
        self.app.cfg.set("brain.native_tools", False)            # exercise the JSON protocol path
        self.app.cfg.set("brain.prewarm", False)

    def test_streams_final_answer_sentence_by_sentence(self):
        FakeOllama.script = [{"pieces": ['{"final": "The sky is blue today. ', 'It may rain later. ', 'Take an umbrella."}']}]
        said = []
        st = Stream(said.append)
        res = self.app.ask("describe the weather outlook for me", source="voice", stream=st)
        self.assertEqual(res.answer, "The sky is blue today. It may rain later. Take an umbrella.")
        self.assertEqual(" ".join(said), res.answer)
        self.assertGreaterEqual(len(said), 2)
        self.assertTrue(FakeOllama.seen[0]["stream"])

    def test_tool_step_is_not_spoken_final_answer_is(self):
        FakeOllama.script = [{"pieces": ['{"tool": "system.time", "args": {}, "say": "Checking the clock for you."}']},
                             {"pieces": ['{"final": "It is late. Time for bed."}']}]
        self.app.cfg.set("brain.direct_answer", False)
        said = []
        res = self.app.ask("could you tell me what time it is", source="voice", stream=Stream(said.append), approver=AlwaysYes())
        self.assertEqual(said, ["It is late. Time for bed."])
        self.assertEqual(res.steps[0]["tool"], "system.time")

    def test_nothing_is_streamed_after_a_failed_step(self):
        FakeOllama.script = [{"pieces": ['{"tool": "fs.read", "args": {"path": "/definitely/missing.txt"}}']},
                             {"pieces": ['{"final": "I read the file. It says hello."}']},
                             {"pieces": ['{"final": "I could not read it. It does not exist."}']}]
        said = []
        res = self.app.ask("please read my missing file", source="voice", stream=Stream(said.append), approver=AlwaysYes())
        self.assertEqual(said, [])                       # a failed step means the answer may still be corrected: nothing spoken early
        self.assertFalse(res.steps[0]["ok"])

    def test_stop_cuts_off_a_slow_model(self):
        FakeOllama.script = [{"pieces": ['{"final": "This reply is ', 'very slow ', 'to arrive ', 'and goes on ', 'and on."}'], "delay": 0.4}]
        said = []
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", self.app.ask("tell me a very long story", source="voice", stream=Stream(said.append))))
        t.start()
        time.sleep(0.5)
        self.assertTrue(self.app.orchestrator.busy())
        t0 = time.time()
        self.app.stop_talking()
        t.join(5)
        self.assertLess(time.time() - t0, 1.8)                    # didn't wait for the whole generation
        self.assertEqual(out["r"].answer, "Okay, stopped.")
        self.assertFalse(out["r"].ok)
        self.assertTrue(self.app.interrupted_voice(out["r"]))
        self.assertFalse(self.app.orchestrator.busy())

    def test_cancel_only_affects_requests_already_running(self):
        self.app.orchestrator.cancel_all()
        FakeOllama.script = [{"pieces": ['{"final": "A fresh request works fine."}']}]
        self.assertEqual(self.app.ask("explain something to me please").answer, "A fresh request works fine.")


class VoiceWiring(PMCase):
    def fake_voice(self):
        said, calls = [], []

        class V:
            def speaker(s):
                return "owner"

            def speak(s, text, follow=True):
                said.append((text, follow))

            def end_turn(s):
                calls.append("end")

            def shut_up(s):
                calls.append("shut_up")

            def is_busy(s):
                return True
        return V(), said, calls

    def test_stop_phrase_while_talking_cancels_instead_of_stopping_music(self):
        app = self.make_app()
        v, said, calls = self.fake_voice()
        app.voice = v
        ran = []
        app.ask = lambda *a, **k: ran.append(a)
        app._on_voice_text("stop")
        self.assertIn("shut_up", calls)
        self.assertEqual(ran, [])
        for phrase in ("wait", "cancel that", "pac man stop", "never mind", "be quiet", "that's enough"):
            self.assertTrue(app.STOP_PHRASE.match(phrase), phrase)
        for phrase in ("stop the music", "wait for me at six", "cancel my reminder"):
            self.assertFalse(app.STOP_PHRASE.match(phrase), phrase)

    def test_stop_when_idle_is_a_normal_command(self):
        app = self.make_app()
        v, said, calls = self.fake_voice()
        v.is_busy = lambda: False
        app.voice = v
        asked = []
        app.ask = lambda text, **k: (asked.append(text), type("R", (), {"answer": "ok", "ok": True})())[1]
        app._on_voice_text("stop")
        time.sleep(0.3)
        self.assertEqual(asked, ["stop"])

    def test_streamed_answer_reopens_listening_once(self):
        app = self.make_app()
        v, said, calls = self.fake_voice()
        v.is_busy = lambda: False
        app.voice = v

        def fake_ask(text, source="user", stream=None, **k):
            stream.begin_call("plain")
            stream.token("Everything was said as it arrived. ")
            stream.commit()
            return type("R", (), {"answer": "Everything was said as it arrived.", "ok": True})()
        app.ask = fake_ask
        app._on_voice_text("tell me something")
        time.sleep(0.4)
        self.assertEqual(said, [("Everything was said as it arrived.", False)])
        self.assertEqual(calls, ["end"])

    def test_streaming_can_be_turned_off(self):
        app = self.make_app()
        app.cfg.set("voice.stream", False)
        v, said, calls = self.fake_voice()
        v.is_busy = lambda: False
        app.voice = v
        got = {}
        app.ask = lambda text, source="user", stream=None, **k: (got.setdefault("s", stream), type("R", (), {"answer": "Plain answer.", "ok": True})())[1]
        app._on_voice_text("hello there friend")
        time.sleep(0.3)
        self.assertIsNone(got["s"])
        self.assertEqual(said, [("Plain answer.", True)])

    def test_stopwatch_needs_consecutive_hits(self):
        from pacman_ai.interface.voice import StopWatch

        class Rec:
            def __init__(self, seq):
                self.seq = list(seq)

            def AcceptWaveform(self, d):
                return False

            def PartialResult(self):
                return json.dumps({"partial": self.seq.pop(0)})

            def Reset(self):
                pass
        sw = StopWatch(Rec(["stop", "[unk]", "stop", "stop"]))
        self.assertEqual([sw.feed(b"x") for _ in range(4)], [False, False, False, True])
        sw2 = StopWatch(Rec(["pac man stop", "pac man stop"]))
        self.assertEqual([sw2.feed(b"x") for _ in range(2)], [False, True])
        sw3 = StopWatch(Rec(["jarvis", "jarvis"]))                       # calling its name while it talks interrupts it too
        self.assertEqual([sw3.feed(b"x") for _ in range(2)], [False, True])


class Business(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.t = [time.time()]
        self.app.crm.now = lambda: self.t[0]
        self.app.contacts.add("Dana Lee", email="dana@example.com", phone="555 987 6543", tags="customer")
        self.app.contacts.add("Sam", phone="555 222 3333", tags="lead")

    def test_deal_lifecycle_and_pipeline(self):
        c = self.app.crm
        self.assertIn("Deal #", c.add("dana", "Website redesign", "$2,000", "quoted", "send contract"))
        c.add("sam", "Logo", "500")
        out = c.deals()
        self.assertIn("Website redesign", out)
        self.assertIn("$2,000.00", out)
        p = c.pipeline()
        self.assertIn("$2,500.00", p)
        self.assertIn("quoted", p)
        self.assertIn("weighted", p)
        self.assertIn("won", c.move("website", "won"))
        p = c.pipeline()
        self.assertIn("1 won ($2,000.00)", p)
        self.assertNotIn("Website", c.deals())
        self.assertIn("Website", c.deals("won"))

    def test_validation(self):
        c = self.app.crm
        with self.assertRaises(ValueError):
            c.add("nobody", "x")
        with self.assertRaises(ValueError):
            c.add("dana", "")
        with self.assertRaises(ValueError):
            c.add("dana", "x", stage="hot")
        c.add("dana", "Same", "10")
        with self.assertRaises(ValueError):
            c.add("dana", "same", "10")
        with self.assertRaises(ValueError):
            c.move("zzz", "won")
        with self.assertRaises(ValueError):
            c.log("dana", "carrier pigeon")

    def test_stage_synonyms(self):
        self.assertEqual(crmmod.stage_of("closed"), "won")
        self.assertEqual(crmmod.stage_of("proposal"), "quoted")
        self.assertIsNone(crmmod.stage_of("banana"))

    def test_followups_rank_and_clear_after_contact(self):
        c = self.app.crm
        c.add("dana", "Website", "2000", "negotiating")
        self.assertEqual(c.followups(), [])
        self.t[0] += 9 * 86400
        f = c.followups()
        self.assertEqual(f[0]["name"], "Dana Lee")
        self.assertIn("negotiating", f[0]["why"])
        c.log("dana", "call", "talked about timeline")
        self.app.crm.now = lambda: self.t[0]
        self.assertTrue(all(x["name"] != "Dana Lee" for x in c.followups()))

    def test_quiet_customers_surface_after_stale_days(self):
        self.t[0] += 30 * 86400
        names = [x["name"] for x in self.app.crm.followups()]
        self.assertIn("Sam", names)

    def test_customer_card_and_history(self):
        c = self.app.crm
        c.add("dana", "Website", "2000")
        c.log("dana", "meeting", "kickoff")
        card = c.customer("dana")
        self.assertIn("Dana Lee", card)
        self.assertIn("Website", card)
        self.assertIn("meeting: kickoff", card)

    def test_sent_messages_land_in_history(self):
        self.app.messenger.opener = lambda u: None
        self.app.messenger.send("dana", "quote attached", via="email")
        self.assertIn("message: email (draft opened): quote attached", self.app.crm.customer("dana"))

    def test_overdue_invoice_in_briefing_line(self):
        self.app.money.invoice_create("Dana Lee", "300", "work", self.home, 14, "Me") if hasattr(self.app.money, "invoice_create") else None
        self.app.db.run("UPDATE invoices SET due='2000-01-01' WHERE paid=0")
        spoken, shown = self.app.crm.business_line()
        self.assertIn("overdue", spoken)

    def test_briefing_includes_business(self):
        from pacman_ai.core import briefing
        self.app.crm.add("dana", "Website", "2000", "quoted")
        said, shown = briefing.build(self.app)
        self.assertIsInstance(said, str)
        self.assertIn("open deal", said)
        self.assertIn("Business:", shown)

    def test_empty_business_adds_nothing(self):
        app = self.make_app()
        self.assertEqual(app.crm.business_line(), ("", ""))

    def test_phrases(self):
        I = offline.intent
        self.assertEqual(I("who should I follow up with")["tool"], "crm.followups")
        self.assertEqual(I("how's business")["tool"], "crm.pipeline")
        self.assertEqual(I("show all deals")["args"]["stage"], "all")
        self.assertEqual(I("how was my week")["tool"], "digest.weekly")
        self.assertEqual(I("mark the website deal as won")["args"], {"ref": "website", "stage": "won"})
        self.assertIsNone(I("tell me about black holes"))
        self.assertEqual(I("tell me about customer dana")["args"]["who"], "dana")


class BriefingSpeech(PMCase):
    def test_real_briefing_is_spoken_as_text_not_letters(self):
        """Regression: build() returns ONE string; joining its first items character by character spoke 'G o o d ...'."""
        import types
        from pacman_ai.winapp.gui import GuiApi
        from pacman_ai.winapp.morning import Morning
        app = self.make_app()
        app.contacts.add("Dana", email="d@example.com")
        app.crm.add("dana", "Site", "1000", "quoted")
        said = []
        app.voice = None
        app._tts = types.SimpleNamespace(speak=lambda t, follow=True: said.append(t), is_busy=lambda: False, shut_up=lambda: None)   # labelled mock speaker
        Morning(GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None), idle_fn=lambda: 0).brief("start")
        self.assertRegex(said[0], r"Good (morning|afternoon|evening)")
        self.assertNotIn("G o o d", said[0])
        self.assertIn("open deal", said[0])


class Weekly(PMCase):
    def test_weekly_is_built_even_with_nothing(self):
        app = self.make_app()
        spoken, full = digest.weekly(app)
        self.assertIn("quiet week", spoken)

    def test_weekly_with_business_and_money(self):
        app = self.make_app()
        app.contacts.add("Dana", email="d@example.com")
        app.crm.add("dana", "Site", "1000")
        app.crm.move("site", "won")
        app.money.add("12.50", "lunch")
        spoken, full = digest.weekly(app)
        self.assertIn("won 1", spoken)
        self.assertIn("spent", spoken)

    def test_due_once_per_week_on_the_chosen_day(self):
        app = self.make_app()
        monday = time.mktime(time.strptime("2026-12-07 09:00", "%Y-%m-%d %H:%M"))
        tuesday = monday + 86400
        self.assertTrue(digest.weekly_due(app.cfg, monday))
        self.assertFalse(digest.weekly_due(app.cfg, tuesday))
        digest.mark_weekly(app.cfg, monday)
        self.assertFalse(digest.weekly_due(app.cfg, monday))
        app.cfg.set("digest.weekly", False)
        self.assertFalse(digest.weekly_due(app.cfg, monday + 7 * 86400))

    def test_the_windows_app_speaks_it_once(self):
        import types
        from pacman_ai.winapp.gui import GuiApi
        from pacman_ai.winapp.morning import Morning
        app = self.make_app()
        monday = time.mktime(time.strptime("2026-12-07 09:00", "%Y-%m-%d %H:%M"))
        said = []
        app.voice = None
        app._tts = types.SimpleNamespace(speak=lambda t, follow=True: said.append(t), is_busy=lambda: False, shut_up=lambda: None)   # labelled mock speaker
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        m = Morning(g, idle_fn=lambda: 0)
        self.assertTrue(m.weekly(monday))
        self.assertFalse(m.weekly(monday))
        self.assertEqual(len(said), 1)
        self.assertTrue(any(x["who"] == "pacman" for x in g.transcript))


if __name__ == "__main__":
    unittest.main()
