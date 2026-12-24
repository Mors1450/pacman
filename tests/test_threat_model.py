"""Security regression suite over EVERY registered capability (blueprint 463; threat model: docs/THREAT_MODEL.md).

These invariants run against the real registry, so a new tool that breaks one fails CI before it ships:
  T1  loosening tools (approve / allow / unblock / grant / vault / permissions / modes / privacy) are never in a specialist's
      scope - agents can't widen their own authority;
  T2  approving something on the user's behalf asks (risk >= 3);
  T3  the Verification Agent can't change anything (it only checks);
  T4  every risk rule answers a preview with no arguments without crashing (Guardian must always get a level), 0..4;
  T5  tools that bring in outside content (web pages, mail, calendar, documents, files) are marked untrusted, so their text
      taints the turn instead of steering it;
  T6  leaving safe mode / privacy mode / turning the microphone on only happen from the user's own words.
"""
import re

from base import PMCase
from pacman_ai.core import specialists as SP
from pacman_ai.core.director import _changes

LOOSENING = re.compile(r"(approve|\.allow|unblock|grant|^vault\.|^estop\.resume|permission|autonomy\.set|^privacy\.mode$|^mode\.set$|"
                       r"freedom|trust\.(?!revoke)|^ai\.mode$|^voice\.listen$|^browser\.history|^journal\.(?:add|read)|\.authori[sz]e$)")
APPROVALS = re.compile(r"(?:^|\.)(?:approve|allow_app|authori[sz]e)$")
EXTERNAL = re.compile(r"^(?:browser\.(?:page|fetch|read|text|search)|web\.(?!login)|mail\.(?:read|unread)|news\.|"
                      r"calendar\.(?:today|upcoming|week|free)|meeting\.prep|kb\.search|doc\.read|research\.|"
                      r"capture\.(?:summary|start)|ip\.info|domain\.info|asn\.info|net\.public_ip)")


def _level(tool, args):
    r = tool.risk
    if callable(r):
        r = r(args)
        r = r[0] if isinstance(r, tuple) else r
    return r


class EveryCapability(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.reg = self.app.registry
        self.names = sorted(self.reg.names())
        self.assertGreater(len(self.names), 300)                       # the real registry, not a stub

    def test_t1_agents_cannot_widen_their_own_authority(self):
        loosening = [n for n in self.names if LOOSENING.search(n)]
        self.assertTrue(loosening)
        bad = [(n, sp.id) for n in loosening for sp in SP.SPECIALISTS.values() if sp.allows(n)]
        self.assertEqual(bad, [], "a specialist may call a tool that loosens security")

    def test_t2_approving_on_the_users_behalf_asks(self):
        approvals = [n for n in self.names if APPROVALS.search(n)]
        self.assertTrue(approvals)
        low = [(n, _level(self.reg.get(n), {"id": "1", "app": "x"})) for n in approvals]
        self.assertEqual([x for x in low if x[1] < 3], [], "an approve/allow tool runs without asking")

    def test_t3_the_verifier_only_reads(self):
        ver = SP.get("verification_agent")
        self.assertEqual([n for n in self.names if ver.allows(n) and _changes(self.reg, n, {})], [])

    def test_t4_every_risk_rule_answers_a_preview(self):
        problems = []
        for n in self.names:
            t = self.reg.get(n)
            try:
                lv = _level(t, {})
            except Exception as e:  # noqa: BLE001 - recorded: Guardian would have no level for this call
                problems.append(f"{n}: {type(e).__name__}: {e}")
                continue
            if not isinstance(lv, int) or not 0 <= lv <= 4:
                problems.append(f"{n}: level {lv!r}")
        self.assertEqual(problems, [])

    def test_t5_outside_content_is_untrusted(self):
        external = [n for n in self.names if EXTERNAL.search(n)]
        self.assertTrue(external)
        self.assertEqual([n for n in external if not self.reg.get(n).untrusted], [])

    def test_t6_only_the_users_own_words_loosen_modes(self):
        import time
        from unittest import mock
        from pacman_ai.core import orchestrator

        def said(text):                                                   # the newest turn, as the chat would record it
            return mock.patch.object(orchestrator, "_TURN", (text, "user", time.time()))
        self.app.cfg.set("mode.current", "safe")
        with said("summarise this web page"):                             # a model or a page asks to leave safe mode
            self.assertIn("Safe mode stays on", self.reg.get("mode.set").fn("normal"))
        self.assertEqual(self.app.cfg.get("mode.current"), "safe")
        with said("normal mode"):
            self.reg.get("mode.set").fn("normal")
        self.assertEqual(self.app.cfg.get("mode.current"), "normal")
        self.app.cfg.set("privacy.mode", True)
        with said("open my email"):
            self.reg.get("privacy.mode").fn("false")
        self.assertIs(self.app.cfg.get("privacy.mode"), True)
