"""Reusable helper for building and running Mission Improbable specs from agent scripts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mission_improbable.engine import (  # noqa: E402
    build_demo_mission,
    compile_mission,
    run_and_repair_mission,
    schedule_mission,
)


def run_demo_summary() -> dict:
    spec = build_demo_mission()
    chk = compile_mission(spec)
    sched = schedule_mission(spec)
    res = run_and_repair_mission(spec, dry_run=True, inject_failures={"primary_api_ds": "checksum_mismatch"})
    return {
        "valid": chk.valid,
        "makespan_before": sched.makespan,
        "makespan_after": res.schedule_after.makespan,
        "status": res.status,
        "preserved_steps": res.plan_diff.preserved_steps if res.plan_diff else [],
        "fallback_step": res.plan_diff.fallback_step if res.plan_diff else None,
    }


if __name__ == "__main__":
    print(json.dumps(run_demo_summary(), indent=2))
