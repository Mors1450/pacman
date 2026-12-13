"""Concurrent specialist workers cannot double-start or double-count one graph task."""
import threading
import unittest

from pacman_ai.core.agent_team import AgentTask, MissionGraph


class AgentGraphConcurrencyTests(unittest.TestCase):
    def test_only_one_worker_can_claim_a_task(self):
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

    def test_verification_keeps_its_worker_slot_during_concurrent_reads(self):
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
        self.assertTrue(all(result == [] for result in ready_results))
        self.assertEqual(graph.tasks["verify"].status, "verifying")
        self.assertEqual(graph.tasks["next"].status, "queued")


if __name__ == "__main__":
    unittest.main()
