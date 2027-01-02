"""Blueprint 183: a whole operator mission saved as a readable Markdown report - outcome tally, every step with its
verification evidence or problem, and the journal timeline - with no raw argument values in it."""
import os

from base import PMCase
from test_v90_operator_missions import add_test_tools

from pacman_ai.core import offline


class Export(PMCase):
    def test_report_has_steps_evidence_timeline_and_no_secret_values(self):
        app = self.make_app()
        add_test_tools(app)
        rt = app.opmissions
        mid = rt.create("send the quarterly numbers", [{"tool": "t.risky", "args": {"to": "secret-recipient-4471"}}],
                        specialist="tester", interactive=False, start=True)
        self.assertEqual(rt.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")
        rt.approve(mid, 1, by="you (test)")
        self.assertEqual(rt.wait(mid, 10), "completed")
        md = rt.export(mid)
        self.assertTrue(md.startswith(f"# Mission #{mid}: send the quarterly numbers"))
        self.assertIn("- **Status:** completed", md)
        self.assertIn("## Outcome", md)
        self.assertIn("## Steps", md)
        self.assertIn("1. **done**", md)
        self.assertIn("## Timeline", md)
        self.assertIn("mission created", md)
        self.assertIn("approv", md.lower())                       # the approval is in the timeline
        timeline = md.split("## Timeline", 1)[1]
        self.assertNotIn("secret-recipient-4471", timeline)        # the journal keeps fingerprints, not values

    def test_tool_writes_the_file_and_routing(self):
        app = self.make_app()
        add_test_tools(app)
        mid = app.opmissions.create("tidy", [{"tool": "t.ok", "args": {}}] if app.registry.get("t.ok") else
                                    [{"tool": "t.risky", "args": {"to": "x"}}], specialist="tester", interactive=False, start=True)
        app.opmissions.wait(mid, 10, until={"completed", "awaiting_approval"})
        out = app.registry.get("op.export").fn(str(mid))
        self.assertIn(f"mission #{mid}", out)
        path = out.split(" to ", 1)[1].rsplit(" (", 1)[0]
        self.assertTrue(os.path.isfile(path), path)
        with open(path, encoding="utf-8") as f:
            self.assertTrue(f.read().startswith(f"# Mission #{mid}"))
        self.assertFalse(os.path.exists(path + ".tmp"))
        self.assertEqual(app.registry.get("op.export").risk, 1)
        with self.assertRaises(ValueError):
            app.opmissions.export(9999)
        self.assertEqual(offline.intent("export mission 3"), {"tool": "op.export", "args": {"id": "3"}})
