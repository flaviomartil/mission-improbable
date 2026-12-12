---
name: mission-improbable
description: Neurosymbolic mission planner, CPM/RCPSP scheduler, and local subgraph repair engine. Use when planning multi-step workflows with dependencies, resource envelopes, fallback OR-branches, and mid-run failure recovery.
---

# Mission Improbable

> *Plans are easy. Surviving reality is harder.*

Compile goals, acceptance criteria, and typed `ActionSchema` templates into a validated DAG + OR-branch graph, schedule with CPM + RCPSP, and recover from mid-run failures via local subgraph repair.

## Core Workflow

1. **Mission Brief & Reality Check** (`mission check`): Rejects cycles, unresolved resources, and unreachable acceptance criteria.
2. **Plan B Factory** (`mission plan`, `mission simulate`): Deterministic CPM critical path, RCPSP resource-constrained schedule, and seeded Monte Carlo makespan percentiles.
3. **Moving Goalposts & Mission Receipts** (`mission run`, `mission repair`, `mission verify`): Transactional execution with SQLite WAL hash-chained logging, `UNKNOWN_EXTERNAL_OUTCOME` halting, and local subgraph repair.
4. **Dossier Export** (`mission --format html --output dossier.html demo`, `mission export`): Dark-mode interactive HTML Gantt & Plan-Diff Repair Dossier or canonical JSON-LD.
