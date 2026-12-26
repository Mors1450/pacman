"""Regression tests built from the user's real audit log (2026-12-06): every web search said 'no results', the model repeated
the same failing search, 'stop the music on spotify' went to web search, 'play a song' only toggled play/pause, and app.open
crashed on firefox (not installed)."""
import json
from unittest import mock

from base import PMCase, AlwaysYes


DDG_LITE = """<table><tr><td><a rel="nofollow" href="https://www.rei.com/ebikes" class='result-link'>Electric Bikes | REI</a></td></tr>
<tr><td class='result-snippet'>Shop <b>e-bikes</b> under $2000.</td></tr>
<tr><td><a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fbest&rut=x" class='result-link'>Best ebikes 2026</a></td></tr>
<tr><td class='result-snippet'>Our picks.</td></tr></table>"""

BING = """<ol id="b_results"><li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&&p=abc&u=a1aHR0cHM6Ly93d3cuZXhhbXBsZS5jb20vZWJpa2Vz&ntb=1">Top <strong>ebikes</strong></a></h2>
<div class="b_caption"><p>The best e-bikes under 2000.</p></div></li>
<li class="b_algo"><h2><a href="https://second.example.net/x">Second</a></h2><p>two</p></li></ol>"""

ROBOT_PAGE = "<html><body><div class='anomaly-modal'>Unfortunately, bots use DuckDuckGo too.</div></body></html>"


class Search(PMCase):
    def test_parsers(self):
        from pacman_ai.computer import web
        lite = web.parse_ddg_lite(DDG_LITE)
        self.assertEqual([r["url"] for r in lite], ["https://www.rei.com/ebikes", "https://example.org/best"])
        self.assertIn("e-bikes", lite[0]["snippet"])
        b = web.parse_bing(BING)
        self.assertEqual(b[0]["url"], "https://www.example.com/ebikes")     # bing's click-tracking link unwrapped
        self.assertEqual(b[0]["title"], "Top ebikes")
        self.assertEqual(len(b), 2)

    def test_falls_through_engines_when_one_returns_a_robot_page(self):
        from pacman_ai.computer import web
        app = self.make_app()
        pages = {"html.duckduckgo.com": ROBOT_PAGE, "lite.duckduckgo.com": ROBOT_PAGE, "www.bing.com": BING}

        def fake_fetch(url, timeout=15, allow_private=False):
            host = url.split("/")[2]
            return url, 200, {}, pages[host]
        with mock.patch.object(web, "fetch", fake_fetch):
            res = web.search("ebikes", app.cfg, None, 5)
        self.assertEqual(res[0]["url"], "https://www.example.com/ebikes")
        self.assertIn("bing: 2 results", web.last_search_report)
        self.assertTrue(any("duckduckgo: 0 results" in r for r in web.last_search_report))

    def test_browser_fallback_and_honest_failure(self):
        from pacman_ai.computer import web, browser
        app = self.make_app()
        with mock.patch.object(web, "fetch", side_effect=web.WebError("blocked")), \
                mock.patch.object(web, "BROWSER_SEARCH", lambda q, n: [{"title": "From Edge", "url": "https://x.example/", "snippet": ""}]):
            self.assertEqual(web.search("ebikes", app.cfg, None, 5)[0]["title"], "From Edge")
        with mock.patch.object(web, "fetch", side_effect=web.WebError("blocked")), mock.patch.object(web, "BROWSER_SEARCH", None):
            out = browser.web_search("ebikes", app.cfg, None, 5)
        self.assertIn("every search engine failed", out)                     # says WHY instead of a bare "no results"


class StopsSearchingInCircles(PMCase):
    def test_same_call_is_not_rerun_and_empty_searches_end_honestly(self):
        app = self.make_app()
        calls = []
        real = app.registry.call

        def counting(name, args, ctx):
            calls.append(name)
            return real(name, args, ctx)
        app.registry.call = counting
        from pacman_ai.computer import web
        q = {"tool": "browser.search", "args": {"query": "ebikes under 2000"}}
        self.script(app, [q, q, {"tool": "browser.search", "args": {"query": "best ebikes"}}, {"tool": "browser.search", "args": {"query": "ebike reviews"}},
                          {"final": "should not get here"}])
        with mock.patch.object(web, "search", return_value=[]):
            r = app.ask("now search for ebikes under 2000 dollars give me the best ones", approver=AlwaysYes())
        self.assertLessEqual(calls.count("browser.search"), 2)              # the log showed 4-8 searches per question
        self.assertIn("can't get any web search results", r.answer)


class RoutesWhatTheUserSaid(PMCase):
    CASES = [
        ("nigga stop the music on spotify", "media.control", {"action": "pause"}),
        ("dude stop the music and find something else", "media.control", {"action": "next"}),
        ("find a new song and play it", "service.go", {"service": "spotify"}),
        ("nothing is playing i said play a song for me", "service.go", {"service": "spotify"}),
        ("find a soong for me then play it not this", "service.go", {"service": "spotify"}),
        ("skip this song", "media.control", {"action": "next"}),
        ("stop the music", "media.control", {"action": "pause"}),
        ("it's just playing the same song", "media.control", {"action": "next"}),
        ("its just playing the same song", "media.control", {"action": "next"}),
        ("Find any viruses or malware on my device", "security.scan_files", {}),
        ("play lofi on spotify", "service.go", {"query": "lofi"}),
        ("now search for ebikes under 2000s dollars give me the best ones", "browser.search", {"query": "best ebikes under 2000 dollars"}),
        ("find me ebikes now", "browser.search", {"query": "ebikes"}),
    ]

    def test_phrases(self):
        from pacman_ai.core.offline import intent
        for text, tool, args in self.CASES:
            with self.subTest(text=text):
                i = intent(text)
                self.assertIsNotNone(i)
                self.assertEqual(i["tool"], tool)
                for k, v in args.items():
                    self.assertEqual(i["args"].get(k), v)


class OpenMissingBrowser(PMCase):
    def test_context_about_missing_firefox_does_not_authorize_opening_apps(self):
        from pacman_ai.ext.registry import explicitly_asked
        self.assertFalse(explicitly_asked("app.open", "I don't have Firefox"))
        self.assertFalse(explicitly_asked("app.open_many", "I don't have Firefox"))
        self.assertTrue(explicitly_asked("app.open", "Open Firefox"))
        self.assertTrue(explicitly_asked("app.open_many", "Open Chrome and Spotify"))

    def test_firefox_not_installed_opens_default_browser(self):
        app = self.make_app()
        from pacman_ai.computer import apps, browser
        from pacman_ai.ext.registry import CallContext
        opened = []
        with mock.patch.object(apps, "open_app", side_effect=FileNotFoundError("[WinError 2] firefox.exe")), \
                mock.patch.object(browser, "open_url", lambda u: opened.append(u) or "ok"):
            r = app.registry.call("app.open", {"name": "firefox"}, CallContext(AlwaysYes(), "user"))
        self.assertTrue(r.ok)
        self.assertIn("default browser", r.output)
        self.assertEqual(opened, ["https://www.google.com"])


class VisionModelIsNotTheChatModel(PMCase):
    def test_small_vision_model_never_picked_as_fast_chat_model(self):
        app = self.make_app()
        from pacman_ai.core.brain import OllamaBackend
        b = OllamaBackend(app.cfg)
        self.assertIsNone(b._fast_model(["llama3.1:8b", "qwen2.5vl:3b"], "llama3.1:8b"))
        self.assertEqual(b._fast_model(["llama3.1:8b", "qwen2.5vl:3b", "llama3.2:3b"], "llama3.1:8b"), "llama3.2:3b")


class AuditTailIsFast(PMCase):
    def test_tail_matches_full_read_and_does_not_read_everything(self):
        import json
        import time as _t
        app = self.make_app()
        with app.audit.path.open("a", encoding="utf-8") as f:
            for i in range(20000):
                f.write(json.dumps({"seq": 100000 + i, "kind": "bulk", "data": {"note": "x" * 80}}) + "\n")
        app.audit.log("last_one", n=1)
        t0 = _t.time()
        rows = app.audit.tail(5)
        dt = _t.time() - t0
        self.assertEqual(rows[-1]["kind"], "last_one")
        self.assertEqual([r["seq"] for r in rows[:4]], [100000 + 19996, 100000 + 19997, 100000 + 19998, 100000 + 19999])
        self.assertLess(dt, 0.05)                                   # was a full parse of every line
        self.assertEqual(len(app.audit.tail(300)), 300)


class TypedFastNoApostrophes(PMCase):
    def test_common_phrases_without_apostrophes(self):
        from pacman_ai.core.offline import intent
        cases = {"whats the weather": "weather.get", "whats on my calendar today": "calendar.today", "whats using my cpu": "system.processes",
                 "whats the news": "news.headlines", "is it going to rain tomorrow": "weather.get", "find my resume": "files.search",
                 "do i need a jacket": "weather.get"}
        for t, tool in cases.items():
            with self.subTest(t=t):
                self.assertEqual((intent(t) or {}).get("tool"), tool)
        self.assertIsNone(intent("text my mom"))                         # no message given: don't send "mom" to "my"
        self.assertEqual(intent("text my mom im running late")["args"]["to"], "my mom")

    def test_weather_tool_reads_wttr_json(self):
        import json
        from pacman_ai.intel.weather import forecast
        app = self.make_app()
        app.cfg.set("briefing.weather_location", "Toronto")
        data = {"nearest_area": [{"areaName": [{"value": "Toronto"}]}],
                "current_condition": [{"temp_C": "-3", "FeelsLikeC": "-8", "weatherDesc": [{"value": "Light snow"}]}],
                "weather": [{"maxtempC": "1", "mintempC": "-6", "hourly": [{"chanceofrain": "10", "chanceofsnow": "70", "weatherDesc": [{"value": "Snow"}]}] * 8},
                            {"maxtempC": "4", "mintempC": "0", "hourly": [{"chanceofrain": "80", "chanceofsnow": "0", "weatherDesc": [{"value": "Rain"}]}] * 8}]}
        seen = []
        fake = lambda url, timeout=8: (seen.append(url) or (url, 200, {}, json.dumps(data)))   # labelled fake wttr.in
        today = forecast(app.cfg, "today", fetch=fake)
        self.assertIn("Toronto now: Light snow, -3°C", today)
        self.assertIn("70% chance of snow", today)
        self.assertIn("warm jacket", today)
        self.assertIn("/Toronto?format=j1", seen[0])
        tom = forecast(app.cfg, "tomorrow", fetch=fake)
        self.assertTrue(tom.startswith("Tomorrow: rain"))
        self.assertIn("umbrella", tom)


class FindMyFile(PMCase):
    def test_find_my_resume_looks_in_usual_folders_when_nothing_is_indexed(self):
        import os
        from unittest import mock
        docs = os.path.join(self.home, "Documents", "jobs")
        os.makedirs(docs)
        open(os.path.join(docs, "Caleb_Resume_2026.pdf"), "w").write("x")
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        app.cfg.set("security.fs_roots", [self.home])
        with mock.patch.dict(os.environ, {"HOME": self.home, "USERPROFILE": self.home}):
            r = app.ask("find my resume")
        self.assertIn("Caleb_Resume_2026.pdf", r.answer)


class FromTheV42Log(PMCase):
    """Phrases and noise from the user's v4.2.0 log (2026-12-06 05:40)."""
    def test_phrases(self):
        from pacman_ai.core.offline import intent
        self.assertEqual(intent("Play from the start.")["args"], {"action": "previous"})
        self.assertEqual(intent("Spotify and play me a song.")["args"]["service"], "spotify")
        self.assertEqual(intent("Pull ups buy me a song.")["tool"], "service.go")        # misheard "Pakman play me a song" must never BUY anything

    def test_room_noise_after_a_reply_is_ignored_but_real_short_commands_are_not(self):
        app = self.make_app()
        for t in ("Geez.", "An air drops.", "Say.", "The it is now the said the."):
            self.assertTrue(app._voice_scrap(t), t)
        for t in ("pause", "next song", "yes", "stop", "what time is it", "thanks", "Did you fix the problem?", "It says access denied."):
            self.assertFalse(app._voice_scrap(t), t)

    def test_known_apps_opening_ports_are_not_alerts(self):
        from pacman_ai.security import monitor
        self.assertIn("spotify.exe", monitor.KNOWN_LISTENER_APPS)
        self.assertIn("nvidia overlay.exe", monitor.KNOWN_LISTENER_APPS)


class CantHearIt(PMCase):
    def test_windows_voice_switch(self):
        from unittest import mock
        from pacman_ai.interface import voice as V
        app = self.make_app()
        v = V.Voice(app.cfg, lambda *_: None)
        app.cfg.set("voice.force_windows_voice", True)
        with mock.patch.dict(__import__("os").environ, {}):
            self.assertEqual(v.engine(), "sapi")                  # Piper skipped when you pick the Windows voice

    def test_briefing_has_no_jargon(self):
        from pacman_ai.core import briefing
        app = self.make_app()
        for i in range(30):
            app.security.raise_alert("medium", "files", f"noise {i}", f"k{i}")
        spoken, shown = briefing.build(app)
        for bad in ("Guardian", "Self-study", "open alert", "audit trail", "linux"):
            self.assertNotIn(bad, shown)
            self.assertNotIn(bad, spoken)


class AlertFlood(PMCase):
    """The user's PC showed {'high': 95, 'low': 240, 'medium': 2104} open alerts: the same findings re-added every scan."""
    def test_same_finding_is_one_alert_and_dismissed_stays_quiet(self):
        app = self.make_app()
        app.cfg.set("security.alert_cooldown", 0)
        for _ in range(50):
            app.security.raise_alert("medium", "files", "C:\\Temp\\x.exe: executable file in a temporary directory", "f:x")
        self.assertEqual(len(app.security.alerts(True, 100)), 1)
        app.security.ack()
        self.assertIsNone(app.security.raise_alert("medium", "files", "same again", "f:x"))     # you dismissed it: quiet for a week
        self.assertIsNotNone(app.security.raise_alert("high", "files", "worse now", "f:x"))     # unless it got worse

    def test_old_duplicates_are_collapsed_on_start(self):
        app = self.make_app()
        for i in range(20):
            app.db.run("INSERT INTO alerts(ts,sev,source,message,key) VALUES (?,?,?,?,?)", (i, "medium", "files", "dup", "k1"))
        app.security.collapse_duplicates()
        self.assertEqual(len(app.security.alerts(True, 100)), 1)


class PingPong(PMCase):
    def test_a_b_a_b_loop_is_cut_off(self):
        app = self.make_app()
        a = {"tool": "system.info", "args": {}}
        b = {"tool": "tools.find", "args": {"query": "x"}}
        bx = lambda i: {"tool": "tools.find", "args": {"query": f"x{i}"}}         # different args so the identical-call guard doesn't fire first
        ax = lambda i: {"tool": "system.info", "args": {"part": str(i)}}
        self.script(app, [ax(1), bx(1), ax(2), bx(2), ax(3), bx(3), ax(4), bx(4), {"final": "never"}])
        r = app.ask("how is my computer doing", approver=AlwaysYes())
        self.assertLessEqual(len(r.steps), 6)
        self.assertNotIn("never", r.answer)
