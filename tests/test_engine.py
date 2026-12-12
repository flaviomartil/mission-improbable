"""Unit tests for the neurosymbolic planner, RCPSP scheduler, and local subgraph repair engine."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mission_improbable.engine import (
    ActionSchema,
    DurationDist,
    MissionSpec,
    ResourceSpec,
    build_demo_mission,
    compile_mission,
    explain_execution,
    run_and_repair_mission,
    schedule_mission,
    simulate_monte_carlo,
)


class EngineTests(unittest.TestCase):
    def test_demo_compile_valid(self) -> None:
        spec = build_demo_mission()
        chk = compile_mission(spec)
        self.assertTrue(chk.valid, chk.errors)
        self.assertIn("dataset_source", chk.fallback_branches)
        self.assertIn("mirror_local_ds", chk.fallback_branches["dataset_source"])

    def test_cycle_rejected(self) -> None:
        spec = build_demo_mission()
        spec.edges.append(("receipt_verify", "lit_fetch"))
        chk = compile_mission(spec)
        self.assertFalse(chk.valid)
        self.assertTrue(any("cycle" in e.lower() for e in chk.errors))

    def test_unresolved_resource_rejected(self) -> None:
        spec = build_demo_mission()
        spec.steps.append(
            ActionSchema(
                step_id="quantum_step",
                title="Quantum Step",
                phase="execute",
                preconditions=["mission_brief_ready"],
                effects=[],
                duration=DurationDist(1.0, 2.0, 3.0),
                cost=1.0,
                resources={"tpu_pod": 1.0},
            )
        )
        chk = compile_mission(spec)
        self.assertFalse(chk.valid)
        self.assertTrue(any("tpu_pod" in e for e in chk.errors))

    def test_rcpsp_schedule_feasible(self) -> None:
        spec = build_demo_mission()
        sched = schedule_mission(spec)
        self.assertTrue(sched.feasible, sched.violations)
        self.assertLessEqual(sched.makespan, spec.deadline)
        self.assertLessEqual(sched.total_cost, spec.budget)
        self.assertTrue(len(sched.critical_path) >= 3)

    def test_monte_carlo_deterministic(self) -> None:
        spec = build_demo_mission()
        s1 = simulate_monte_carlo(spec, n_trials=50, seed=123)
        s2 = simulate_monte_carlo(spec, n_trials=50, seed=123)
        self.assertEqual(s1, s2)
        self.assertGreaterEqual(s1["p90_makespan"], s1["p50_makespan"])

    def test_halt_on_unknown_external_outcome(self) -> None:
        spec = build_demo_mission()
        res = run_and_repair_mission(
            spec,
            dry_run=True,
            inject_failures={"primary_api_ds": "UNKNOWN_EXTERNAL_OUTCOME"},
        )
        self.assertEqual(res.status, "HALTED_UNKNOWN_OUTCOME")
        self.assertEqual(res.step_statuses["primary_api_ds"], "HALTED_UNKNOWN_OUTCOME")

    def test_local_subgraph_repair_preserves_completed_milestones(self) -> None:
        spec = build_demo_mission()
        res = run_and_repair_mission(
            spec,
            dry_run=True,
            inject_failures={"primary_api_ds": "checksum_mismatch"},
        )
        self.assertEqual(res.status, "REPAIRED_COMPLETED")
        self.assertIsNotNone(res.plan_diff)
        assert res.plan_diff is not None
        self.assertEqual(res.plan_diff.failed_step, "primary_api_ds")
        self.assertEqual(res.plan_diff.fallback_step, "mirror_local_ds")
        self.assertIn("lit_fetch", res.plan_diff.preserved_steps)
        self.assertIn("env_lock", res.plan_diff.preserved_steps)
        self.assertTrue(res.plan_diff.within_budget)
        self.assertTrue(res.plan_diff.within_deadline)
        self.assertTrue(all(r["passed"] for r in res.acceptance_receipts))
        self.assertTrue(res.chain_verified)
        exp = explain_execution(res)
        self.assertIsNotNone(exp["repair_explanation"])


if __name__ == "__main__":
    unittest.main()
