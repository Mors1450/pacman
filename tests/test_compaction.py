"""Context compaction (blueprint 321 / 5 / 281): old messages are summarised, not forgotten - live, under a tight prompt
budget, and after a restart. Extractive (no model). Real orchestrator/context; the 'conversation' is labelled test data."""
import unittest

from base import PMCase
from pacman_ai.core import compaction as C


def convo(n, start=0):
    out = []
    for i in range(start, start + n):
        out.append({"role": "user", "content": f"Request number {i}: please handle item {i}. Thanks a lot for that."})
        out.append({"role": "assistant", "content": f"Done with item {i}. All good.\nSaved the report to C:\\Users\\me\\report{i}.txt\nNothing else."})
    return out


class Folding(unittest.TestCase):
    def test_digest_keeps_asks_answers_and_facts(self):
        lines = C.fold("", convo(1))
        self.assertIn("User asked: Request number 0: please handle item 0.", lines)
        self.assertIn("Pakman: Done with item 0.", lines)
        self.assertIn("• Saved the report to C:\\Users\\me\\report0.txt", lines)
        self.assertNotIn("Nothing else", lines)                              # plain filler lines are not kept

    def test_secrets_are_redacted(self):
        s = C.fold("", [{"role": "user", "content": "my key is sk-abcdefghijklmnopqrstuvwxyz0123456789 keep it"}])
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz0123456789", s)

    def test_cap_drops_plain_lines_before_facts(self):
        s = C.fold("", convo(60), max_chars=1600)
        self.assertLessEqual(len(s), 1600)
        self.assertIn("report59.txt", s)
        facts = [x for x in s.splitlines() if x.startswith("•")]
        self.assertGreater(len(facts), len(s.splitlines()) // 2)             # facts outlive plain lines

    def test_deterministic(self):
        self.assertEqual(C.fold("", convo(10)), C.fold("", convo(10)))


class InTheOrchestrator(PMCase):
    def test_messages_beyond_the_window_are_summarised_into_the_prompt(self):
        app = self.make_app()
        o = app.orchestrator
        with o._hlock:
            o.history[:] = convo(20)                                       # 40 messages
            o._trim_history()
        self.assertEqual(len(o.history), o.KEEP)
        self.assertEqual(o.earlier_count, 16)
        self.assertIn("Request number 0", o.earlier)
        system, msgs = app.orchestrator.context.build("what did I ask first?", o.history, earlier=(o.earlier, o.earlier_count))
        self.assertIn("EARLIER IN THIS CONVERSATION (compressed summary of 16 older message(s)", system)
        self.assertIn("User asked: Request number 0", system)

    def test_restart_rebuilds_the_same_summary_from_the_saved_transcript(self):
        app = self.make_app()
        rows = convo(30)
        app.orchestrator.restore_history(rows)
        first = app.orchestrator.earlier
        self.assertIn("report0.txt", first)
        self.assertEqual(len(app.orchestrator.history), app.orchestrator.KEEP)
        again = self.make_app()                                            # "after a restart": a fresh app, same transcript
        again.orchestrator.restore_history(rows)
        self.assertEqual(again.orchestrator.earlier, first)
        app.orchestrator.reset()
        self.assertEqual((app.orchestrator.earlier, app.orchestrator.earlier_count), ("", 0))

    def test_a_tight_budget_summarises_recent_messages_instead_of_dropping_them(self):
        app = self.make_app()
        app.cfg.set("brain.context_chars", 9000)
        long_pairs = []
        for i in range(4):                                                 # the last 6 stay verbatim and are long: something must go
            long_pairs += [{"role": "user", "content": f"Question {i} " + "q" * 900}, {"role": "assistant", "content": f"Answer {i} " + "a" * 900}]
        hist = [{"role": "user", "content": "Remember the build number 4.7.2 for the release."},
                {"role": "assistant", "content": "Noted.\nSaved build 4.7.2 to C:\\work\\release.txt"}] + long_pairs
        system, msgs = app.orchestrator.context.build("and now?", hist)
        self.assertNotIn("4.7.2", " ".join(m["content"] for m in msgs))     # it did not fit verbatim...
        self.assertIn("EARLIER IN THIS CONVERSATION", system)              # ...so it is summarised instead of lost
        self.assertIn("• Saved build 4.7.2 to C:\\work\\release.txt", system)
        self.assertEqual(msgs[0]["role"], "user")

    def test_chat_turns_feed_the_summary(self):
        app = self.make_app()
        self.script(app, [f"answer {i}" for i in range(20)])
        for i in range(15):
            app.orchestrator.run(f"tell me something about topic {i} please", source="user")
        o = app.orchestrator
        self.assertLessEqual(len(o.history), o.KEEP)
        self.assertGreater(o.earlier_count, 0)
        self.assertIn("topic 0", o.earlier)


if __name__ == "__main__":
    unittest.main()
