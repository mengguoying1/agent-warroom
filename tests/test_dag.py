import unittest

from agent_warroom import dag_engine as dage


class TestDagEngine(unittest.TestCase):
    def test_cycle_detection(self) -> None:
        nodes = dage.normalize_dag_nodes([
            {"id": "a", "agent": "codex", "prompt": "step a", "depends_on": ["b"]},
            {"id": "b", "agent": "claude", "prompt": "step b", "depends_on": ["a"]},
        ])
        ok, err, topo = dage.validate_dag(nodes)
        self.assertFalse(ok)
        self.assertIn("Cycle", err)
        self.assertEqual(topo, [])

    def test_diamond_dag_and_context_forwarding(self) -> None:
        nodes = dage.normalize_dag_nodes([
            {"id": "plan", "agent": "commander", "prompt": "Design plan"},
            {"id": "fe", "agent": "codex", "prompt": "Build UI", "depends_on": ["plan"]},
            {"id": "be", "agent": "claude", "prompt": "Build API", "depends_on": ["plan"]},
            {"id": "qa", "agent": "desktop-a", "prompt": "Verify", "depends_on": ["fe", "be"]},
        ])
        ok, err, topo = dage.validate_dag(nodes)
        self.assertTrue(ok, err)
        self.assertEqual(topo[0], "plan")
        self.assertEqual(topo[-1], "qa")

        r0, _, st0 = dage.step_dag_state(nodes)
        self.assertEqual([n["node_id"] for n in r0], ["plan"])
        self.assertEqual(st0, "running")

        nodes[0]["status"] = "completed"
        nodes[0]["result"] = "Spec v1 approved"
        r1, _, _ = dage.step_dag_state(nodes)
        self.assertEqual(sorted(n["node_id"] for n in r1), ["be", "fe"])

        ctx = dage.build_upstream_context(nodes[1], nodes)
        self.assertIn("Spec v1 approved", ctx)

    def test_transitive_failure_blocking(self) -> None:
        nodes = dage.normalize_dag_nodes([
            {"id": "n1", "agent": "codex", "prompt": "first"},
            {"id": "n2", "agent": "claude", "prompt": "second", "depends_on": ["n1"]},
            {"id": "n3", "agent": "desktop-b", "prompt": "third", "depends_on": ["n2"]},
        ])
        nodes[0]["status"] = "failed"
        ready, blocked, overall = dage.step_dag_state(nodes)
        self.assertEqual(ready, [])
        self.assertEqual(len(blocked), 2)
        self.assertEqual(nodes[1]["status"], "blocked")
        self.assertEqual(nodes[2]["status"], "blocked")
        self.assertEqual(overall, "failed")


if __name__ == "__main__":
    unittest.main()
