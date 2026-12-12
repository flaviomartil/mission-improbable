---
name: mission
description: Neurosymbolic mission planner, CPM/RCPSP scheduler, and local subgraph repair engine. Use when planning multi-step workflows with dependencies, resource envelopes, fallback OR-branches, and mid-run failure recovery. Triggers on `/mission`, `mission plan`, `mission repair`, or `mission demo`.
---

# Mission Improbable (`/mission`)

> *Plans are easy. Surviving reality is harder.*

Use **Mission Improbable** to compile goals, typed `ActionSchema` steps, resource envelopes, and disjunctive fallback branches into a verified DAG, schedule it with CPM + RCPSP, and survive mid-run failures via local subgraph repair without throwing away completed milestones.

## Quick Commands

```bash
# Check runtime & read-only policy
mission doctor

# Run built-in benchmark replication demo (mid-run checksum failure + repair)
mission --dry-run demo

# Export interactive dark-mode HTML Gantt & Plan-Diff Repair Dossier
mission --dry-run --format html --output dossier.html demo

# Validate a custom mission JSON
mission --config references/example_mission.json check
mission --config references/example_mission.json plan
mission --config references/example_mission.json simulate --trials 200 --seed 42
```

## Safety & Policy Contract

- **Read-only by default**: Mutating runs require `--dry-run` or a digest-bound `ActionIntent` minted via `mission approve`.
- **Workspace containment**: All file reads and writes are strictly contained inside the workspace root.
- **No guessing**: On `UNKNOWN_EXTERNAL_OUTCOME`, execution halts cleanly and logs the exact diagnostic.
