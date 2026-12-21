import unittest
import threading

from pacman_ai.core.agent_team import AgentTask, MissionGraph, ROLE_MANIFESTS, role_for_choice
from pacman_ai.core.actions import ActionSpec, StepState as SS
from pacman_ai.core.missionrt import MissionRuntime


class SevenRoleRuntimeTests(unittest.TestCase):
    def test_mission_runtime_preserves_verification_in_graph_contract(self):
        runtime = object.__new__(MissionRuntime)
        spec = ActionSpec.from_dict({
            "tool": "fs.write",
            "verify": {"kind": "builtin"},
        })

        queued = runtime._graph_tasks({"specialist": "software_engineer"}, specs=[spec])[0]
        self.assertTrue(queued.requires_verification)

        row = {"idx": 1, "status": SS.VERIFYING, "attempts": 1, "result": "written", "error": ""}
        verifying = runtime._graph_tasks({"specialist": "software_engineer"}, rows=[row], specs=[spec])[0]
        self.assertEqual(verifying.status, "verifying")
        self.assertTrue(verifying.requires_verification)

        parked_row = {"idx": 1, "status": SS.AWAITING_APPROVAL, "attempts": 0, "result": "", "error": ""}
        parked = runtime._graph_tasks({"specialist": "software_engineer"}, rows=[parked_row], specs=[spec])[0]
        parked_graph = MissionGraph([parked], max_concurrency=1)
        self.assertEqual(parked.status, "awaiting_approval")
        self.assertEqual(parked_graph.ready(), [])
        restored_parked = MissionGraph.from_snapshot(parked_graph.snapshot())
        self.assertEqual(restored_parked.tasks["1"].status, "awaiting_approval")
        self.assertEqual(restored_parked.ready(), [])

    def test_registry_contains_the_seven_defined_roles(self):
        self.assertEqual(len(ROLE_MANIFESTS), 7)
        self.assertEqual(
            {role.id for role in ROLE_MANIFESTS},
            {"mission_director", "research_agent", "software_engineer", "windows_operator",
             "intelligence_analyst", "memory_context", "verification_agent"},
        )

    def test_existing_specialist_choices_resolve_to_team_roles(self):
        self.assertEqual(role_for_choice("mission_operator").id, "mission_director")
        self.assertEqual(role_for_choice("researcher").id, "research_agent")
        self.assertEqual(role_for_choice("screen_operator").id, "windows_operator")
        self.assertEqual(role_for_choice("music_operator").id, "windows_operator")
        self.assertIsNone(role_for_choice("unknown_specialist"))

    def test_dependency_order_and_bounded_parallelism(self):
        graph = MissionGraph([
            AgentTask("research", "research_agent", "Gather evidence"),
            AgentTask("analyze", "intelligence_analyst", "Analyze evidence", ("research",)),
            AgentTask("verify", "verification_agent", "Verify analysis", ("analyze",)),
            AgentTask("independent", "software_engineer", "Inspect isolated code"),
        ], max_concurrency=2)

        self.assertEqual([task.id for task in graph.ready()], ["research", "independent"])
        graph.start("research")
        graph.start("independent")
        self.assertEqual(graph.ready(), [])
        graph.finish("research", ok=True, result="Evidence gathered", evidence=["source:local-test"])
        self.assertEqual([task.id for task in graph.ready()], ["analyze"])
        graph.finish("independent", ok=True, result="Inspection complete")
        graph.start("analyze")
        graph.finish("analyze", ok=True, result="Analysis complete")
        graph.start("verify")
        graph.finish("verify", ok=True, result="Verified", evidence=["check:independent"])
        self.assertEqual(graph.tasks["verify"].status, "done")
        tasks = {t["id"]: t for t in graph.snapshot()["tasks"]}                 # tasks keep their defined order; look verify up by id
        self.assertEqual(tasks["verify"]["evidence"], ["check:independent"])

    def test_rejects_unknown_roles_missing_dependencies_and_cycles(self):
        with self.assertRaisesRegex(ValueError, "unknown agent role"):
            MissionGraph([AgentTask("x", "made_up", "Do work")])
        with self.assertRaisesRegex(ValueError, "unknown dependencies"):
            MissionGraph([AgentTask("x", "research_agent", "Do work", ("missing",))])
        with self.assertRaisesRegex(ValueError, "cycle"):
            MissionGraph([
                AgentTask("a", "research_agent", "A", ("b",)),
                AgentTask("b", "verification_agent", "B", ("a",)),
            ])

    def test_retry_budget_and_pending_cancellation(self):
        graph = MissionGraph([
            AgentTask("retry", "software_engineer", "Run tests", max_attempts=2),
            AgentTask("later", "research_agent", "Research later"),
        ], max_concurrency=1)
        graph.start("retry")
        graph.finish("retry", ok=False, error="test failure")
        graph.retry("retry")
        graph.start("retry")
        graph.finish("retry", ok=False, error="still failing")
        with self.assertRaisesRegex(ValueError, "exhausted"):
            graph.retry("retry")
        self.assertEqual(graph.cancel_pending(), 1)
        self.assertEqual(graph.tasks["later"].status, "cancelled")


    def test_checkpoint_restore_never_reexecutes_interrupted_work_implicitly(self):
        graph = MissionGraph([
            AgentTask("unsafe", "windows_operator", "Change a setting", max_attempts=2),
            AgentTask("safe", "research_agent", "Read a public source", max_attempts=2, retry_safe=True),
        ], max_concurrency=2)
        graph.start("unsafe")
        graph.start("safe")
        restored = MissionGraph.from_snapshot(graph.snapshot())
        self.assertEqual(restored.tasks["unsafe"].status, "interrupted")
        self.assertEqual(restored.tasks["safe"].status, "interrupted")
        with self.assertRaisesRegex(ValueError, "needs review"):
            restored.retry("unsafe")
        restored.retry("safe")
        self.assertEqual(restored.tasks["safe"].status, "queued")
        self.assertEqual(restored.tasks["safe"].attempts, 1)

    def test_string_false_never_grants_retry_safe_permission(self):
        graph = MissionGraph([AgentTask("action", "windows_operator", "Change a setting", max_attempts=2)])
        graph.start("action")
        snapshot = graph.snapshot()
        snapshot["tasks"][0]["retry_safe"] = "false"
        restored = MissionGraph.from_snapshot(snapshot)
        with self.assertRaisesRegex(ValueError, "needs review"):
            restored.retry("action")

    def test_failed_dependencies_block_descendants_and_recover_after_retry(self):
        graph = MissionGraph([
            AgentTask("research", "research_agent", "Gather evidence", max_attempts=2),
            AgentTask("analyze", "intelligence_analyst", "Analyze evidence", ("research",)),
            AgentTask("verify", "verification_agent", "Verify analysis", ("analyze",)),
        ])
        graph.start("research")
        graph.finish("research", ok=False, error="source unavailable")
        self.assertEqual(graph.ready(), [])
        self.assertEqual(graph.tasks["analyze"].status, "blocked")
        self.assertEqual(graph.tasks["verify"].status, "blocked")

        graph.retry("research")
        graph.start("research")
        graph.finish("research", ok=True, result="Evidence recovered")
        self.assertEqual([task.id for task in graph.ready()], ["analyze"])
        self.assertEqual(graph.tasks["verify"].status, "blocked")
        graph.start("analyze")
        graph.finish("analyze", ok=True, result="Analysis complete")
        self.assertEqual([task.id for task in graph.ready()], ["verify"])

    def test_verification_requires_explicit_independent_result(self):
        graph = MissionGraph([AgentTask("task", "software_engineer", "Change a file")])
        graph.start("task")
        graph.finish("task", ok=True, result="File changed")
        graph.begin_verification("task")
        self.assertEqual(graph.tasks["task"].status, "verifying")
        graph.verify("task", passed=False, evidence=["file hash mismatch"], warning="output did not match")
        self.assertEqual(graph.tasks["task"].status, "failed")
        self.assertEqual(graph.tasks["task"].evidence, ("file hash mismatch",))
        with self.assertRaisesRegex(ValueError, "awaiting verification"):
            graph.verify("task", passed=True)

    def test_structured_handoff_round_trips_with_bounded_fields(self):
        graph = MissionGraph([
            AgentTask("research", "research_agent", "Gather evidence",
                      parent_task_id="root", correlation_id="corr-17"),
        ])
        graph.handoff(
            "research",
            inputs=[{"source": "https://example.test", "summary": "Evidence"}],
            expected_output="research_summary",
            warnings=["source date not available"],
            confidence=0.8,
        )
        snapshot = graph.snapshot()
        restored = MissionGraph.from_snapshot(snapshot)
        task = restored.tasks["research"]
        self.assertEqual(task.parent_task_id, "root")
        self.assertEqual(task.correlation_id, "corr-17")
        self.assertEqual(task.inputs[0]["source"], "https://example.test")
        self.assertEqual(task.expected_output, "research_summary")
        self.assertEqual(task.warnings, ("source date not available",))
        self.assertEqual(task.confidence, 0.8)

    def test_handoff_rejects_invalid_confidence_and_non_mapping_inputs(self):
        graph = MissionGraph([AgentTask("research", "research_agent", "Gather evidence")])
        with self.assertRaisesRegex(ValueError, "confidence"):
            graph.handoff("research", confidence=1.1)
        with self.assertRaisesRegex(TypeError, "dictionaries"):
            graph.handoff("research", inputs=["not-a-mapping"])

    def test_checkpoint_restore_rejects_malformed_collections_instead_of_dropping_state(self):
        graph = MissionGraph([
            AgentTask("research", "research_agent", "Gather evidence",
                      inputs=({"source": "local", "summary": "checked"},),
                      evidence=("source:local",), warnings=("one caveat",)),
        ])
        cases = [
            ("depends_on", "not-a-list", "depends_on must be a list"),
            ("evidence", "not-a-list", "evidence must be a list"),
            ("warnings", "not-a-list", "warnings must be a list"),
            ("inputs", [{"source": "ok"}, "silently discarded before"], "inputs must be a list of objects"),
            ("attempts", True, "attempts must be an integer"),
            ("max_attempts", 0, "max_attempts must be an integer"),
            ("confidence", float("nan"), "confidence must be between 0 and 1"),
        ]
        for field, value, expected in cases:
            with self.subTest(field=field):
                snapshot = graph.snapshot()
                snapshot["tasks"][0][field] = value
                with self.assertRaisesRegex(ValueError, expected):
                    MissionGraph.from_snapshot(snapshot)

    def test_checkpoint_restore_rejects_non_integer_concurrency(self):
        graph = MissionGraph([AgentTask("research", "research_agent", "Gather evidence")])
        snapshot = graph.snapshot()
        snapshot["max_concurrency"] = "3"
        with self.assertRaisesRegex(ValueError, "max_concurrency must be an integer"):
            MissionGraph.from_snapshot(snapshot)

    def test_mission_graph_rejects_coerced_concurrency_limits(self):
        for value in (True, False, 2.5, "2"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "max_concurrency must be an integer"):
                    MissionGraph([], max_concurrency=value)



    def test_verification_consumes_a_concurrency_slot_until_it_finishes(self):
        graph = MissionGraph([
            AgentTask("first", "software_engineer", "Complete a code change"),
            AgentTask("second", "research_agent", "Research a separate question"),
        ], max_concurrency=1)
        graph.start("first")
        graph.finish("first", ok=True, result="change complete")
        graph.begin_verification("first")

        self.assertEqual(graph.ready(), [])
        with self.assertRaisesRegex(ValueError, "not ready"):
            graph.start("second")

        graph.verify("first", passed=True, evidence=["independent check passed"])
        self.assertEqual([task.id for task in graph.ready()], ["second"])

    def test_cannot_start_blocked_or_over_limit_tasks(self):
        graph = MissionGraph([
            AgentTask("one", "research_agent", "One"),
            AgentTask("two", "research_agent", "Two"),
            AgentTask("three", "research_agent", "Three"),
        ], max_concurrency=2)
        graph.start("one")
        graph.start("two")
        with self.assertRaisesRegex(ValueError, "not ready"):
            graph.start("three")


    def test_only_one_concurrent_worker_can_claim_a_task(self):
        graph = MissionGraph(
            [AgentTask("shared", "research_agent", "Gather shared evidence", max_attempts=3)],
            max_concurrency=3,
        )
        workers = 16
        gate = threading.Barrier(workers)
        outcomes = []
        outcome_lock = threading.Lock()

        def claim():
            gate.wait(timeout=5)
            try:
                graph.start("shared")
                result = "started"
            except ValueError:
                result = "rejected"
            with outcome_lock:
                outcomes.append(result)

        threads = [threading.Thread(target=claim) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)

        self.assertTrue(all(not thread.is_alive() for thread in threads), "worker claim threads did not finish")
        self.assertEqual(outcomes.count("started"), 1)
        self.assertEqual(outcomes.count("rejected"), workers - 1)
        self.assertEqual(graph.tasks["shared"].status, "running")
        self.assertEqual(graph.tasks["shared"].attempts, 1)

    def test_verification_keeps_worker_slot_during_concurrent_scheduler_reads(self):
        graph = MissionGraph([
            AgentTask("verify", "verification_agent", "Verify evidence"),
            AgentTask("next", "research_agent", "Research next"),
        ], max_concurrency=1)
        graph.start("verify")
        graph.finish("verify", ok=True, result="worker claims completion")
        graph.begin_verification("verify")

        ready_results = []
        threads = [threading.Thread(target=lambda: ready_results.append(graph.ready())) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(ready_results), 8)
        self.assertTrue(all(result == [] for result in ready_results))
        self.assertEqual(graph.tasks["verify"].status, "verifying")
        self.assertEqual(graph.tasks["next"].status, "queued")


    def test_required_verification_blocks_dependents_until_independent_check(self):
        graph = MissionGraph([
            AgentTask("build", "software_engineer", "Make a change", requires_verification=True),
            AgentTask("review", "verification_agent", "Independently verify the change", ("build",)),
        ], max_concurrency=1)
        graph.start("build")
        graph.finish("build", ok=True, result="Worker reports success")

        self.assertEqual(graph.tasks["build"].status, "verifying")
        self.assertEqual(graph.ready(), [])
        self.assertEqual(graph.tasks["review"].status, "queued")

        graph.verify("build", passed=True, evidence=["fresh test run passed"])
        self.assertEqual([task.id for task in graph.ready()], ["review"])

    def test_failed_required_verification_blocks_dependents(self):
        graph = MissionGraph([
            AgentTask("build", "software_engineer", "Make a change", requires_verification=True),
            AgentTask("deploy", "windows_operator", "Perform dependent action", ("build",)),
        ], max_concurrency=1)
        graph.start("build")
        graph.finish("build", ok=True, result="Worker reports success", requires_verification=True)
        graph.verify("build", passed=False, evidence=["expected output missing"])

        self.assertEqual(graph.tasks["build"].status, "failed")
        self.assertEqual(graph.ready(), [])
        self.assertEqual(graph.tasks["deploy"].status, "blocked")

    def test_verification_requirement_survives_checkpoint_restore(self):
        graph = MissionGraph([
            AgentTask("build", "software_engineer", "Make a change", requires_verification=True),
        ])
        restored = MissionGraph.from_snapshot(graph.snapshot())
        self.assertTrue(restored.tasks["build"].requires_verification)
        restored.start("build")
        restored.finish("build", ok=True, result="Worker reports success")
        self.assertEqual(restored.tasks["build"].status, "verifying")

    def test_verification_requirement_rejects_non_boolean_override(self):
        graph = MissionGraph([
            AgentTask("build", "software_engineer", "Make a change", requires_verification=True),
        ])
        graph.start("build")
        with self.assertRaisesRegex(TypeError, "boolean"):
            graph.finish("build", ok=True, requires_verification="false")


if __name__ == "__main__":
    unittest.main()
