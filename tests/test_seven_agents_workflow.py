"""All seven agents in ONE real mission-runtime workflow (not role definitions or dashboard cards).

Mission Director = the runtime itself: it dispatches by dependency (research + analyst in parallel, both read-only), hands the
memory agent the published deliverables, serializes the mutating engineer and operator steps, routes the engineer's review request
to the Verification Agent as a new dependency-ordered step, and has the Verification Agent independently check the operator's
step. Every specialist calls REAL tools in its own scope (memory.search, system.info, fs.write in its private folder, fs.list,
artifact.*, review.*); only the model's choices are scripted (RoleModel, MOCK). Evidence: Unit (portable)."""
import json
import os
import re

from test_agent_handoffs import _Base, all_text, first_artifact, last


def private_dir(system):
    return re.search(r"YOUR PRIVATE WORKSPACE: (.+?)\. Save", system).group(1)


def verifier(msgs, sys):
    """Scripted Verification Agent: a routed REVIEW -> read, then respond; a VERIFY task -> read, then a JSON verdict."""
    text, tail = all_text(msgs), last(msgs)
    review = re.search(r"REVIEW #(\d+): check artifact ([0-9a-f]{16})", text)
    if review:
        if "Integrity: hash checked" not in text:
            return {"tool": "artifact.read", "args": {"artifact": review.group(2)}}
        if "Review #" not in text:
            return {"tool": "review.respond", "args": {"review": review.group(1), "verdict": "approved", "notes": "build/test/sign present"}}
        return {"final": "review done"}
    if "Integrity: hash checked" not in text:
        return {"tool": "artifact.read", "args": {"artifact": re.search(r"- ([0-9a-f]{16}): observed\.md", text).group(1)}}
    return {"final": '{"verdict":"passed","evidence":"observed.md says nothing changed"}'}


class SevenAgents(_Base):
    def test_full_team_mission(self):
        m = self.model({
            "research_agent": [
                {"tool": "artifact.publish", "args": {"text": "Checklist: build, test, sign.", "name": "research.md",
                                                      "description": "three release steps"}},
                {"final": "research published"}],
            "intelligence_analyst": [
                {"tool": "system.info", "args": {}},
                {"tool": "artifact.publish", "args": {"text": "PC health: enough memory and disk for a build.", "name": "health.md",
                                                      "description": "from system.info"}},
                {"final": "health published"}],
            "memory_context": [
                {"tool": "memory.search", "args": {"query": "release checklist"}},
                lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": re.findall(r"- ([0-9a-f]{16}): research\.md", all_text(msgs))[0]}},
                lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": re.findall(r"- ([0-9a-f]{16}): health\.md", all_text(msgs))[0]}},
                {"tool": "artifact.publish", "args": {"text": "Plan: build, test, sign; no stored notes; PC is ready.", "name": "context.md",
                                                      "description": "memory.search + research.md + health.md"}},
                {"final": "context published"}],
            "software_engineer": [
                lambda msgs, sys: {"tool": "fs.write", "args": {"path": os.path.join(private_dir(sys), "release.ps1"),
                                                               "content": "Write-Output 'build; test; sign'\n"}},
                lambda msgs, sys: {"tool": "artifact.publish", "args": {"path": os.path.join(private_dir(sys), "release.ps1"),
                                                                       "description": "release script from analysis.md"}},
                lambda msgs, sys: {"tool": "review.request", "args": {"artifact": re.findall(r"Published: ([0-9a-f]{16})", all_text(msgs))[-1],
                                                                     "reviewer": "verification_agent", "question": "does it follow the plan?"}},
                {"final": "script published, review requested"}],
            "windows_operator": [
                lambda msgs, sys: {"tool": "fs.list", "args": {"path": private_dir(sys)}},
                {"tool": "artifact.publish", "args": {"text": "Workspace folder listed; nothing changed.", "name": "observed.md",
                                                      "description": "operator observation"}},
                {"final": "observed"}],
            "verification_agent": [lambda m, s: verifier(m, s)] * 6,               # decides from what the runtime showed it (review task or verify task)
        })
        rt = self.app.opmissions
        mid = rt.create("Prepare the release", [
            {"kind": "delegate", "task": "research the release steps", "specialist": "research_agent"},
            {"kind": "delegate", "task": "check the PC can build", "specialist": "intelligence_analyst"},
            {"kind": "delegate", "task": "combine with what we know", "specialist": "memory_context", "depends_on": [1, 2]},
            {"kind": "delegate", "task": "write the release script", "specialist": "software_engineer", "depends_on": [3]},
            {"kind": "delegate", "task": "look at the workspace", "specialist": "windows_operator", "depends_on": [4],
             "verify": {"kind": "agent"}}], specialist="research_agent", interactive=False, start=True)
        self.assertEqual(rt.wait(mid, 60), "completed", rt.status_text(mid))
        steps = {s["idx"]: s for s in rt.get(mid)["steps"]}
        owners = {i: json.loads(self.app.db.one("SELECT spec FROM op_steps WHERE id=?", (s["id"],))["spec"])["specialist"] for i, s in steps.items()}
        self.assertEqual(set(owners.values()), {"memory_context", "research_agent", "intelligence_analyst", "software_engineer",
                                                "windows_operator", "verification_agent"})
        self.assertEqual(len(steps), 6)                                            # the Director added the review step
        st = rt.artifacts
        arts = {a["name"]: a for a in st.list(mid)}
        self.assertEqual(set(arts), {"context.md", "research.md", "health.md", "release.ps1", "observed.md"})
        self.assertEqual({n: a["agent"] for n, a in arts.items()}, {"context.md": "memory_context", "research.md": "research_agent",
                         "health.md": "intelligence_analyst", "release.ps1": "software_engineer", "observed.md": "windows_operator"})
        self.assertEqual(arts["release.ps1"]["verification"], "passed")            # by the reviewer who read it
        self.assertEqual(arts["observed.md"]["verification"], "passed")            # by the independent verifier who read it
        self.assertEqual(arts["context.md"]["verification"], "unverified")         # nobody checked it: not claimed
        uses = {(u["agent"], u["artifact_id"]) for u in st.uses(mid)}
        for n in ("research.md", "health.md"):
            self.assertIn(("memory_context", arts[n]["id"]), uses)
        j = [x["event"] for x in rt.journal(mid, 500)]
        self.assertIn("parallel", j)                                               # research + analyst together
        self.assertIn("review_routed", j)
        self.assertIn("agent_verified", j)
        t = {i: self.app.db.one("SELECT started, ended FROM op_steps WHERE id=?", (s["id"],)) for i, s in steps.items()}
        self.assertGreaterEqual(t[3]["started"], max(t[1]["ended"], t[2]["ended"]))
        self.assertGreaterEqual(t[5]["started"], t[4]["ended"])
        self.assertFalse(any(e.get("kind") == "tool_out_of_scope" for e in self.app.audit.tail(400)))
        calls = {r for r, _ in m.calls}
        self.assertTrue({"memory_context", "research_agent", "intelligence_analyst", "software_engineer", "windows_operator",
                         "verification_agent"} <= calls)
        # the engineer's file was really written in its own private folder and published byte-for-byte
        ws = json.loads(self.app.db.one("SELECT scope FROM op_missions WHERE id=?", (mid,))["scope"])["workspace"]
        self.assertEqual(st.consume(arts["release.ps1"]["id"], mid, "t", "windows_operator", ws)["text"].strip(),
                         "Write-Output 'build; test; sign'")
