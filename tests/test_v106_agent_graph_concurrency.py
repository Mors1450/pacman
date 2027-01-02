"""MissionGraph concurrency invariants: claims are atomic and verification consumes capacity."""
import threading
import unittest

from pacman_ai.core.agent_team import AgentTask, MissionGraph


class AgentGraphConcurrencyTests(unittest.TestCase):
    def _race(self, workers, action):
        gate = threading.Barrier(len(workers))
        outcomes = []
        lock = threading.Lock()

        def run(item):
            gate.wait(timeout=5)
            try:
                action(item)
                result = "started"
            except ValueError:
                result = "rejected"
            with lock:
                outcomes.append(result)

        threads = [threading.Thread(target=run, args=(item,)) for item in workers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)

        self.assertTrue(all(not thread.is_alive() for thread in threads), "worker claim threads did not finish")
        return outcomes

    def test_only_one_worker_can_claim_a_task(self):
        graph = MissionGraph(
            [AgentTask("shared", "research_agent", "Gather shared evidence", max_attempts=3)],
            max_concurrency=3,
        )
        outcomes = self._race(list(range(16)), lambda _: graph.start("shared"))

        self.assertEqual(outcomes.count("started"), 1)
        self.assertEqual(outcomes.count("rejected"), 15)
        self.assertEqual(graph.tasks["shared"].status, "running")
        self.assertEqual(graph.tasks["shared"].attempts, 1)

    def test_concurrent_claims_never_exceed_the_worker_limit(self):
        graph = MissionGraph(
            [AgentTask(f"task-{i}", "research_agent", f"Research item {i}") for i in range(6)],
            max_concurrency=2,
        )
        outcomes = self._race(list(graph.tasks), graph.start)

        self.assertEqual(outcomes.count("started"), 2)
        self.assertEqual(outcomes.count("rejected"), 4)
        self.assertEqual(
            sum(task.status == "running" for task in graph.tasks.values()),
            2,
        )

    def test_verification_keeps_its_worker_slot_until_check_finishes(self):
        graph = MissionGraph(
            [
                AgentTask("verify", "verification_agent", "Verify evidence"),
                AgentTask("next", "research_agent", "Research next"),
            ],
            max_concurrency=1,
        )
        graph.start("verify")
        graph.finish("verify", ok=True, result="worker claims completion", requires_verification=True)

        self.assertEqual(graph.tasks["verify"].status, "verifying")
        self.assertEqual(graph.ready(), [])

        graph.verify("verify", passed=True, evidence=["independent state check"])
        self.assertEqual([task.id for task in graph.ready()], ["next"])


if __name__ == "__main__":
    unittest.main()
