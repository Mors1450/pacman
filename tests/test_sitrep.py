"""'Status report' (core/sitrep.py): the situation RIGHT NOW from Pakman's own records. Real runtime/db; the missions below
are real missions made with recording FAKE tools; nothing in the report is invented."""
from base import PMCase
from pacman_ai.ext.registry import Tool


class StatusReport(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.registry.register(Tool("weather.get", "FAKE", {"when?": "w"}, lambda when="": (_ for _ in ()).throw(RuntimeError("FAKE down")), 0, "test"))
        self.app.registry.register(Tool("app.windows", "FAKE", {}, lambda: "Notepad", 0, "test"))
        self.app.security.last_sample = {"cpu": 10, "mem_pct": 40, "disk_pct": 50}       # labelled test reading (the box varies)

    def report(self):
        from pacman_ai.core import sitrep
        return sitrep.build(self.app)

    def test_all_quiet(self):
        spoken, shown = self.report()
        self.assertTrue(spoken.startswith("All quiet"))

    def test_what_didnt_finish_and_what_needs_a_decision(self):
        rt = self.app.opmissions
        rt.backoff_base = 0.01
        ok = rt.create("list windows", [{"tool": "app.windows", "args": {}}], specialist="windows_operator", interactive=False, start=True)
        bad = rt.create("check the weather", [{"tool": "weather.get", "args": {}, "specialist": "research_agent"}],
                        specialist="windows_operator", interactive=False, start=True)
        rt.wait(ok, 20), rt.wait(bad, 20)
        spoken, shown = self.report()
        self.assertIn(f"#{bad} failed - check the weather", shown)
        self.assertIn("retry mission N", shown)
        self.assertIn("Finished in the last 24 h: 1 mission.", shown)
        self.assertIn("1 mission didn't finish today.", spoken)
        self.assertTrue(spoken.startswith("Nothing needs you;"))
        sid = rt._steps(bad)[0]["id"]
        self.app.db.run("UPDATE op_steps SET status='uncertain' WHERE id=?", (sid,))
        spoken, shown = self.report()
        self.assertIn(f"mission #{bad} step 1", shown)
        self.assertFalse(spoken.startswith("Nothing needs you"))

    def test_estop_is_first(self):
        self.app.guardian.emergency_stop("test")
        try:
            spoken, shown = self.report()
            self.assertTrue(shown.startswith("The emergency stop is ON"), shown)
        finally:
            self.app.guardian.resume()

    def test_pc_warnings_only_when_they_matter(self):
        self.app.security.last_sample = {"cpu": 10, "mem_pct": 95, "disk_pct": 93}
        spoken, shown = self.report()
        self.assertIn("PC: disk 93% full, memory 95% used.", shown)

    def test_routing_and_tool(self):
        from pacman_ai.core.offline import intent
        for q in ("status report", "sitrep", "what needs my attention", "what are you working on"):
            self.assertEqual((intent(q) or {}).get("tool"), "status.report", q)
        self.assertEqual(intent("briefing")["tool"], "briefing.run")
        r = self.app.registry.call("status.report", {})
        self.assertTrue(r.ok, r.output)
