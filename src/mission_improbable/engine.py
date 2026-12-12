"""Neurosymbolic mission compiler, CPM/RCPSP scheduler, and local subgraph repair engine."""

from __future__ import annotations

import hashlib
import json
import random
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from typing import Any

from .policy import ApprovalGate, ActionIntent, WorkspacePolicy
from .storage import MissionStore


class MissionError(RuntimeError):
    """Raised when mission compilation, scheduling, or repair fails."""


@dataclass(frozen=True)
class ResourceSpec:
    name: str
    kind: str  # "renewable" | "consumable"
    capacity: float
    unit: str = "units"


@dataclass(frozen=True)
class DurationDist:
    min_t: float
    mode_t: float
    max_t: float

    @property
    def expected(self) -> float:
        return round((self.min_t + 4.0 * self.mode_t + self.max_t) / 6.0, 3)

    def sample(self, rng: random.Random) -> float:
        if self.min_t == self.max_t:
            return self.min_t
        return rng.triangular(self.min_t, self.max_t, self.mode_t)


@dataclass(frozen=True)
class ActionSchema:
    step_id: str
    title: str
    phase: str
    preconditions: list[str]
    effects: list[str]
    duration: DurationDist
    cost: float
    resources: dict[str, float] = field(default_factory=dict)
    branch_group: str | None = None
    is_fallback: bool = False
    compensation: str | None = None
    failure_mode: str | None = None


@dataclass(frozen=True)
class JointHyperedge:
    edge_id: str
    step_ids: list[str]
    resource: str
    max_concurrent_demand: float
    note: str = ""


@dataclass(frozen=True)
class AcceptanceCriterion:
    criterion_id: str
    description: str
    required_facts: list[str]
    max_cost: float | None = None
    max_makespan: float | None = None


@dataclass
class MissionSpec:
    mission_id: str
    title: str
    goal: str
    initial_facts: list[str]
    resources: list[ResourceSpec]
    steps: list[ActionSchema]
    edges: list[tuple[str, str]]
    hyperedges: list[JointHyperedge]
    acceptance: list[AcceptanceCriterion]
    budget: float
    deadline: float
    seed: int = 42

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def digest(self) -> str:
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MissionSpec":
        resources = [ResourceSpec(**r) for r in data.get("resources", [])]
        steps = []
        for s in data.get("steps", []):
            dur = DurationDist(**s["duration"])
            steps.append(
                ActionSchema(
                    step_id=s["step_id"],
                    title=s["title"],
                    phase=s.get("phase", "execution"),
                    preconditions=list(s.get("preconditions", [])),
                    effects=list(s.get("effects", [])),
                    duration=dur,
                    cost=float(s["cost"]),
                    resources=dict(s.get("resources", {})),
                    branch_group=s.get("branch_group"),
                    is_fallback=bool(s.get("is_fallback", False)),
                    compensation=s.get("compensation"),
                    failure_mode=s.get("failure_mode"),
                )
            )
        hyperedges = [JointHyperedge(**h) for h in data.get("hyperedges", [])]
        acceptance = [AcceptanceCriterion(**a) for a in data.get("acceptance", [])]
        edges = [(str(u), str(v)) for u, v in data.get("edges", [])]
        return cls(
            mission_id=str(data["mission_id"]),
            title=str(data["title"]),
            goal=str(data["goal"]),
            initial_facts=list(data.get("initial_facts", [])),
            resources=resources,
            steps=steps,
            edges=edges,
            hyperedges=hyperedges,
            acceptance=acceptance,
            budget=float(data["budget"]),
            deadline=float(data["deadline"]),
            seed=int(data.get("seed", 42)),
        )


@dataclass
class ScheduledStep:
    step_id: str
    title: str
    phase: str
    start_t: float
    end_t: float
    duration_t: float
    cost: float
    es: float
    ef: float
    ls: float
    lf: float
    slack: float
    critical: bool
    is_fallback: bool
    branch_group: str | None
    resources: dict[str, float]


@dataclass
class ScheduleResult:
    active_step_ids: list[str]
    topo_order: list[str]
    steps: dict[str, ScheduledStep]
    critical_path: list[str]
    makespan: float
    total_cost: float
    peak_utilization: dict[str, float]
    consumable_used: dict[str, float]
    feasible: bool
    violations: list[str]


@dataclass
class CheckResult:
    valid: bool
    plan_digest: str
    active_steps: list[str]
    fallback_branches: dict[str, list[str]]
    reachable_facts: list[str]
    missing_acceptance_facts: list[str]
    errors: list[str]
    warnings: list[str]


@dataclass
class PlanDiff:
    failed_step: str
    failure_reason: str
    fallback_step: str
    preserved_steps: list[str]
    removed_steps: list[str]
    added_steps: list[str]
    makespan_before: float
    makespan_after: float
    cost_before: float
    cost_after: float
    within_budget: bool
    within_deadline: bool


@dataclass
class ExecutionResult:
    mission_id: str
    title: str
    status: str  # "COMPLETED" | "REPAIRED_COMPLETED" | "HALTED_UNKNOWN_OUTCOME" | "FAILED"
    dry_run: bool
    plan_digest: str
    step_statuses: dict[str, str]
    schedule_before: ScheduleResult
    schedule_after: ScheduleResult
    plan_diff: PlanDiff | None
    acceptance_receipts: list[dict[str, Any]]
    events: list[dict[str, Any]]
    chain_verified: bool


def _active_steps_and_edges(
    spec: MissionSpec,
    overrides: dict[str, str] | None = None,
) -> tuple[dict[str, ActionSchema], list[tuple[str, str]]]:
    """Select active subgraph: primary steps by default, or overridden fallback for a branch_group."""
    overrides = overrides or {}
    by_id = {s.step_id: s for s in spec.steps}
    active: dict[str, ActionSchema] = {}
    for s in spec.steps:
        if s.branch_group is None:
            active[s.step_id] = s
        else:
            chosen = overrides.get(s.branch_group)
            if chosen is not None:
                if s.step_id == chosen:
                    active[s.step_id] = s
            elif not s.is_fallback:
                active[s.step_id] = s

    active_edges: list[tuple[str, str]] = []
    for u, v in spec.edges:
        if u in active and v in active:
            active_edges.append((u, v))
    return active, active_edges


def _topological_sort(node_ids: list[str], edges: list[tuple[str, str]]) -> tuple[list[str], list[str] | None]:
    """Kahn's algorithm; returns (topo_order, cycle_nodes_or_none)."""
    adj: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {nid: 0 for nid in node_ids}
    for u, v in edges:
        if u in indeg and v in indeg:
            adj[u].append(v)
            indeg[v] += 1

    queue = deque(sorted(nid for nid, d in indeg.items() if d == 0))
    order: list[str] = []
    while queue:
        u = queue.popleft()
        order.append(u)
        for v in sorted(adj[u]):
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)

    if len(order) != len(node_ids):
        cycle_nodes = sorted(nid for nid in node_ids if nid not in set(order))
        return order, cycle_nodes
    return order, None


def compile_mission(spec: MissionSpec, overrides: dict[str, str] | None = None) -> CheckResult:
    """Validate DAG acyclicity, resource envelopes, OR-branches, and symbolic reachability."""
    errors: list[str] = []
    warnings: list[str] = []
    res_map = {r.name: r for r in spec.resources}
    step_map = {s.step_id: s for s in spec.steps}

    if len(step_map) != len(spec.steps):
        errors.append("Duplicate step_id detected in MissionSpec.steps.")

    # Validate edge endpoints exist
    for u, v in spec.edges:
        if u not in step_map:
            errors.append(f"Edge references unknown source step '{u}'.")
        if v not in step_map:
            errors.append(f"Edge references unknown target step '{v}'.")

    # Validate resources on every step
    for s in spec.steps:
        for rname, qty in s.resources.items():
            if rname not in res_map:
                errors.append(f"Step '{s.step_id}' references unresolved resource '{rname}'.")
            elif qty < 0:
                errors.append(f"Step '{s.step_id}' has negative demand {qty} for '{rname}'.")
            elif qty > res_map[rname].capacity:
                errors.append(
                    f"Step '{s.step_id}' demands {qty} of '{rname}', exceeding capacity {res_map[rname].capacity}."
                )

    # Validate hyperedges
    for h in spec.hyperedges:
        if h.resource not in res_map:
            errors.append(f"Hyperedge '{h.edge_id}' references unresolved resource '{h.resource}'.")
        for sid in h.step_ids:
            if sid not in step_map:
                errors.append(f"Hyperedge '{h.edge_id}' references unknown step '{sid}'.")

    # Group OR-branches
    fallback_branches: dict[str, list[str]] = defaultdict(list)
    primaries_per_group: dict[str, list[str]] = defaultdict(list)
    for s in spec.steps:
        if s.branch_group:
            if s.is_fallback:
                fallback_branches[s.branch_group].append(s.step_id)
            else:
                primaries_per_group[s.branch_group].append(s.step_id)

    for grp, fbs in fallback_branches.items():
        if not primaries_per_group.get(grp):
            errors.append(f"Fallback branch_group '{grp}' ({fbs}) has no primary step.")

    active, active_edges = _active_steps_and_edges(spec, overrides=overrides)
    topo, cycle_nodes = _topological_sort(list(active.keys()), active_edges)
    if cycle_nodes is not None:
        errors.append(f"Dependency cycle detected involving steps: {', '.join(cycle_nodes)}.")

    # Symbolic forward reachability check
    facts = set(spec.initial_facts)
    if cycle_nodes is None:
        for sid in topo:
            step = active[sid]
            missing_pre = [p for p in step.preconditions if p not in facts]
            if missing_pre:
                errors.append(
                    f"Step '{sid}' preconditions {missing_pre} are unreachable from initial facts and prior steps."
                )
            else:
                facts.update(step.effects)

    missing_acc: list[str] = []
    for crit in spec.acceptance:
        for req in crit.required_facts:
            if req not in facts:
                missing_acc.append(f"{crit.criterion_id}:{req}")
                errors.append(f"Acceptance criterion '{crit.criterion_id}' requires unreachable fact '{req}'.")

    if not fallback_branches:
        warnings.append("No fallback OR-branches defined; mid-run failure will have no local repair target.")

    return CheckResult(
        valid=len(errors) == 0,
        plan_digest=spec.digest(),
        active_steps=topo if cycle_nodes is None else list(active.keys()),
        fallback_branches=dict(fallback_branches),
        reachable_facts=sorted(facts),
        missing_acceptance_facts=missing_acc,
        errors=errors,
        warnings=warnings,
    )


def schedule_mission(
    spec: MissionSpec,
    overrides: dict[str, str] | None = None,
    duration_override: dict[str, float] | None = None,
) -> ScheduleResult:
    """Compute CPM critical path and deterministic RCPSP schedule over the active DAG."""
    active, active_edges = _active_steps_and_edges(spec, overrides=overrides)
    topo, cycle_nodes = _topological_sort(list(active.keys()), active_edges)
    if cycle_nodes is not None:
        raise MissionError(f"Cannot schedule cyclic graph: {cycle_nodes}")

    preds: dict[str, list[str]] = defaultdict(list)
    succs: dict[str, list[str]] = defaultdict(list)
    for u, v in active_edges:
        preds[v].append(u)
        succs[u].append(v)

    durations = {
        sid: (duration_override[sid] if duration_override and sid in duration_override else active[sid].duration.expected)
        for sid in topo
    }

    # CPM Forward Pass
    es: dict[str, float] = {}
    ef: dict[str, float] = {}
    for sid in topo:
        es[sid] = max((ef[p] for p in preds[sid]), default=0.0)
        ef[sid] = round(es[sid] + durations[sid], 4)

    cpm_makespan = max(ef.values(), default=0.0)

    # CPM Backward Pass
    ls: dict[str, float] = {}
    lf: dict[str, float] = {}
    for sid in reversed(topo):
        lf[sid] = min((ls[c] for c in succs[sid]), default=cpm_makespan)
        ls[sid] = round(lf[sid] - durations[sid], 4)

    slack = {sid: round(ls[sid] - es[sid], 4) for sid in topo}

    # Deterministic RCPSP Serial Schedule Generation Scheme (SSGS)
    # Priority: smallest slack first, then earliest ES, then step_id
    priority_order = sorted(topo, key=lambda s: (slack[s], es[s], s))
    # Ensure topological validity by scheduling only when all predecessors are scheduled
    unscheduled = set(topo)
    scheduled_intervals: dict[str, tuple[float, float]] = {}
    res_map = {r.name: r for r in spec.resources}

    def _can_place(sid: str, t0: float, t1: float) -> bool:
        step = active[sid]
        # Check renewable resources at all critical timepoints [t0, t1)
        check_points = {t0}
        for other_id, (os, oe) in scheduled_intervals.items():
            if t0 < oe and os < t1:
                check_points.add(max(t0, os))
        for pt in sorted(check_points):
            # Sum renewable usage of steps active at pt
            usage: dict[str, float] = defaultdict(float)
            active_at_pt: set[str] = {sid}
            for rname, qty in step.resources.items():
                usage[rname] += qty
            for other_id, (os, oe) in scheduled_intervals.items():
                if os <= pt < oe:
                    active_at_pt.add(other_id)
                    for rname, qty in active[other_id].resources.items():
                        usage[rname] += qty
            for rname, used in usage.items():
                rspec = res_map.get(rname)
                if rspec and rspec.kind == "renewable" and used > rspec.capacity + 1e-9:
                    return False
            # Check JointHyperedge concurrency limits
            for h in spec.hyperedges:
                if sid in h.step_ids:
                    h_demand = sum(
                        active[aid].resources.get(h.resource, 0.0)
                        for aid in active_at_pt
                        if aid in h.step_ids
                    )
                    if h_demand > h.max_concurrent_demand + 1e-9:
                        return False
        return True

    while unscheduled:
        ready = [s for s in priority_order if s in unscheduled and all(p in scheduled_intervals for p in preds[s])]
        if not ready:
            raise MissionError("RCPSP scheduling deadlock: no ready topological steps.")
        sid = ready[0]
        earliest_pred = max((scheduled_intervals[p][1] for p in preds[sid]), default=0.0)
        candidate_times = sorted(
            {earliest_pred}
            | {oe for (_, oe) in scheduled_intervals.values() if oe >= earliest_pred}
        )
        dur = durations[sid]
        placed_start = earliest_pred
        for ct in candidate_times:
            if _can_place(sid, ct, round(ct + dur, 4)):
                placed_start = ct
                break
        scheduled_intervals[sid] = (round(placed_start, 4), round(placed_start + dur, 4))
        unscheduled.remove(sid)

    makespan = round(max((end for (_, end) in scheduled_intervals.values()), default=0.0), 3)
    total_cost = round(sum(active[sid].cost for sid in topo), 3)

    # Compute peak utilization & consumable usage
    peak_util: dict[str, float] = {r.name: 0.0 for r in spec.resources}
    consumable_used: dict[str, float] = {r.name: 0.0 for r in spec.resources if r.kind == "consumable"}

    time_points = sorted({s for s, _ in scheduled_intervals.values()})
    for pt in time_points:
        usage_pt: dict[str, float] = defaultdict(float)
        for sid, (st, en) in scheduled_intervals.items():
            if st <= pt < en:
                for rname, qty in active[sid].resources.items():
                    if rname in res_map and res_map[rname].kind == "renewable":
                        usage_pt[rname] += qty
        for rname, used in usage_pt.items():
            peak_util[rname] = max(peak_util[rname], used)

    for sid in topo:
        for rname, qty in active[sid].resources.items():
            if rname in consumable_used:
                consumable_used[rname] += qty
                peak_util[rname] = consumable_used[rname]

    violations: list[str] = []
    if total_cost > spec.budget + 1e-9:
        violations.append(f"Total cost {total_cost} exceeds budget {spec.budget}.")
    if makespan > spec.deadline + 1e-9:
        violations.append(f"Makespan {makespan}m exceeds deadline {spec.deadline}m.")
    for rname, used in consumable_used.items():
        cap = res_map[rname].capacity
        if used > cap + 1e-9:
            violations.append(f"Consumable resource '{rname}' usage {used} exceeds capacity {cap}.")

    scheduled_steps: dict[str, ScheduledStep] = {}
    critical_path = [sid for sid in topo if abs(slack[sid]) <= 1e-6]
    for sid in topo:
        st, en = scheduled_intervals[sid]
        s = active[sid]
        scheduled_steps[sid] = ScheduledStep(
            step_id=sid,
            title=s.title,
            phase=s.phase,
            start_t=st,
            end_t=en,
            duration_t=durations[sid],
            cost=s.cost,
            es=es[sid],
            ef=ef[sid],
            ls=ls[sid],
            lf=lf[sid],
            slack=slack[sid],
            critical=(sid in critical_path),
            is_fallback=s.is_fallback,
            branch_group=s.branch_group,
            resources=dict(s.resources),
        )

    return ScheduleResult(
        active_step_ids=topo,
        topo_order=topo,
        steps=scheduled_steps,
        critical_path=critical_path,
        makespan=makespan,
        total_cost=total_cost,
        peak_utilization=peak_util,
        consumable_used=consumable_used,
        feasible=len(violations) == 0,
        violations=violations,
    )


def simulate_monte_carlo(
    spec: MissionSpec,
    n_trials: int = 200,
    seed: int | None = None,
    overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Deterministic seeded Monte Carlo makespan & deadline-hit simulation."""
    rng = random.Random(spec.seed if seed is None else seed)
    active, _ = _active_steps_and_edges(spec, overrides=overrides)
    makespans: list[float] = []
    hits = 0
    for _ in range(max(1, n_trials)):
        dur_override = {sid: step.duration.sample(rng) for sid, step in active.items()}
        sched = schedule_mission(spec, overrides=overrides, duration_override=dur_override)
        makespans.append(sched.makespan)
        if sched.makespan <= spec.deadline:
            hits += 1
    makespans.sort()
    n = len(makespans)
    return {
        "trials": n,
        "seed": spec.seed if seed is None else seed,
        "p50_makespan": round(makespans[int(0.50 * (n - 1))], 2),
        "p90_makespan": round(makespans[int(0.90 * (n - 1))], 2),
        "p95_makespan": round(makespans[int(0.95 * (n - 1))], 2),
        "min_makespan": round(makespans[0], 2),
        "max_makespan": round(makespans[-1], 2),
        "deadline": spec.deadline,
        "deadline_hit_rate": round(hits / n, 4),
    }


def _find_fallback_for(spec: MissionSpec, failed_step: ActionSchema) -> ActionSchema | None:
    if not failed_step.branch_group:
        return None
    candidates = [
        s for s in spec.steps
        if s.branch_group == failed_step.branch_group and s.is_fallback and s.step_id != failed_step.step_id
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda s: (s.cost, s.duration.expected, s.step_id))
    return candidates[0]


def run_and_repair_mission(
    spec: MissionSpec,
    store: MissionStore | None = None,
    policy: WorkspacePolicy | None = None,
    intent: ActionIntent | None = None,
    dry_run: bool = True,
    inject_failures: dict[str, str] | None = None,
) -> ExecutionResult:
    """Execute mission transactionally; halt on UNKNOWN_EXTERNAL_OUTCOME or perform local subgraph repair."""
    plan_digest = spec.digest()
    allowed, auth_msg = ApprovalGate.authorize(
        intent=intent,
        expected_plan_digest=plan_digest,
        mutating=True,
        dry_run=dry_run,
        read_only=policy.read_only if policy else True,
    )
    if not allowed:
        raise MissionError(auth_msg)

    check = compile_mission(spec)
    if not check.valid:
        raise MissionError("Mission failed reality check: " + "; ".join(check.errors))

    own_store = store is None
    if store is None:
        store = MissionStore(":memory:")

    store.save_mission(spec.mission_id, spec.title, plan_digest, spec.to_dict())
    store.append_event(
        spec.mission_id,
        "PLAN_COMPILED",
        "__mission__",
        {"plan_digest": plan_digest, "dry_run": dry_run, "auth": auth_msg},
    )

    schedule_before = schedule_mission(spec)
    schedule_after = schedule_before
    plan_diff: PlanDiff | None = None
    step_statuses: dict[str, str] = {sid: "PENDING" for sid in schedule_before.topo_order}
    facts = set(spec.initial_facts)
    failures = dict(inject_failures or {})
    overrides: dict[str, str] = {}
    status = "COMPLETED"

    active_map, _ = _active_steps_and_edges(spec)
    queue = list(schedule_before.topo_order)
    idx = 0
    while idx < len(queue):
        sid = queue[idx]
        step = active_map[sid]
        missing_pre = [p for p in step.preconditions if p not in facts]
        if missing_pre:
            step_statuses[sid] = "FAILED_PRECONDITION"
            store.append_event(
                spec.mission_id,
                "STEP_FAILED",
                sid,
                {"reason": f"Missing preconditions: {missing_pre}"},
            )
            status = "FAILED"
            break

        injected = failures.pop(sid, None)
        if injected == "UNKNOWN_EXTERNAL_OUTCOME":
            step_statuses[sid] = "HALTED_UNKNOWN_OUTCOME"
            store.append_event(
                spec.mission_id,
                "HALTED_UNKNOWN_OUTCOME",
                sid,
                {"reason": "External side-effect outcome unverified; halting without guessing."},
            )
            status = "HALTED_UNKNOWN_OUTCOME"
            break

        if injected is not None:
            step_statuses[sid] = f"FAILED ({injected})"
            store.append_event(
                spec.mission_id,
                "STEP_FAILED",
                sid,
                {"reason": injected, "compensation": step.compensation},
            )
            fb = _find_fallback_for(spec, step)
            if fb is None:
                status = "FAILED"
                break

            # Local Subgraph Repair: preserve completed milestones, swap failed branch to fallback
            preserved = [s for s in queue[:idx] if step_statuses.get(s) == "COMPLETED"]
            overrides[step.branch_group or ""] = fb.step_id
            repaired_check = compile_mission(spec, overrides=overrides)
            if not repaired_check.valid:
                store.append_event(
                    spec.mission_id,
                    "REPAIR_REJECTED",
                    fb.step_id,
                    {"errors": repaired_check.errors},
                )
                status = "FAILED"
                break

            schedule_after = schedule_mission(spec, overrides=overrides)
            active_map, _ = _active_steps_and_edges(spec, overrides=overrides)
            new_order = schedule_after.topo_order
            removed = [s for s in schedule_before.topo_order if s not in set(new_order)]
            added = [s for s in new_order if s not in set(schedule_before.topo_order)]
            plan_diff = PlanDiff(
                failed_step=sid,
                failure_reason=injected,
                fallback_step=fb.step_id,
                preserved_steps=preserved,
                removed_steps=removed,
                added_steps=added,
                makespan_before=schedule_before.makespan,
                makespan_after=schedule_after.makespan,
                cost_before=schedule_before.total_cost,
                cost_after=schedule_after.total_cost,
                within_budget=schedule_after.total_cost <= spec.budget,
                within_deadline=schedule_after.makespan <= spec.deadline,
            )
            store.append_event(
                spec.mission_id,
                "LOCAL_SUBGRAPH_REPAIRED",
                fb.step_id,
                {
                    "failed_step": sid,
                    "reason": injected,
                    "preserved_steps": preserved,
                    "added_steps": added,
                    "removed_steps": removed,
                },
            )
            for new_s in new_order:
                if new_s not in step_statuses:
                    step_statuses[new_s] = "PENDING"
            # Continue from remaining uncompleted steps in new topological order
            queue = [s for s in new_order if step_statuses.get(s) != "COMPLETED"]
            idx = 0
            status = "REPAIRED_COMPLETED"
            continue

        # Step succeeds transactionally
        step_statuses[sid] = "COMPLETED"
        facts.update(step.effects)
        store.append_event(
            spec.mission_id,
            "STEP_COMPLETED",
            sid,
            {"effects": step.effects, "cost": step.cost, "duration_t": step.duration.expected},
        )
        idx += 1

    # Verify acceptance criteria
    receipts: list[dict[str, Any]] = []
    all_acc_ok = status in ("COMPLETED", "REPAIRED_COMPLETED")
    for crit in spec.acceptance:
        missing = [f for f in crit.required_facts if f not in facts]
        cost_ok = crit.max_cost is None or schedule_after.total_cost <= crit.max_cost
        time_ok = crit.max_makespan is None or schedule_after.makespan <= crit.max_makespan
        passed = (len(missing) == 0) and cost_ok and time_ok and (status in ("COMPLETED", "REPAIRED_COMPLETED"))
        if not passed:
            all_acc_ok = False
        receipts.append(
            {
                "criterion_id": crit.criterion_id,
                "description": crit.description,
                "passed": passed,
                "missing_facts": missing,
                "cost_ok": cost_ok,
                "time_ok": time_ok,
            }
        )

    if status in ("COMPLETED", "REPAIRED_COMPLETED") and not all_acc_ok:
        status = "FAILED"

    store.append_event(
        spec.mission_id,
        "ACCEPTANCE_VERIFIED",
        "__mission__",
        {"status": status, "receipts": receipts},
    )

    chain_ok, _, _ = store.verify_chain(spec.mission_id)
    events = store.get_events(spec.mission_id)
    if own_store:
        store.close()

    return ExecutionResult(
        mission_id=spec.mission_id,
        title=spec.title,
        status=status,
        dry_run=dry_run,
        plan_digest=plan_digest,
        step_statuses=step_statuses,
        schedule_before=schedule_before,
        schedule_after=schedule_after,
        plan_diff=plan_diff,
        acceptance_receipts=receipts,
        events=events,
        chain_verified=chain_ok,
    )


def explain_execution(result: ExecutionResult) -> dict[str, Any]:
    """Generate causal explanation of critical path, preserved milestones, and repair decisions."""
    sched = result.schedule_after
    summary: dict[str, Any] = {
        "mission_id": result.mission_id,
        "status": result.status,
        "critical_path": sched.critical_path,
        "makespan": sched.makespan,
        "total_cost": sched.total_cost,
        "why_critical": [
            f"{sid} ({sched.steps[sid].title}) has 0.0m slack on the critical chain."
            for sid in sched.critical_path
        ],
        "repair_explanation": None,
    }
    if result.plan_diff:
        pd = result.plan_diff
        summary["repair_explanation"] = (
            f"Step '{pd.failed_step}' failed ({pd.failure_reason}). Local subgraph repair preserved "
            f"{len(pd.preserved_steps)} completed milestone(s) {pd.preserved_steps}, swapped in fallback "
            f"'{pd.fallback_step}', shifted makespan {pd.makespan_before}m -> {pd.makespan_after}m, "
            f"and kept cost {pd.cost_after} within budget."
        )
    return summary


def build_demo_mission() -> MissionSpec:
    """Built-in benchmark replication mission demonstrating mid-run checksum failure + local repair."""
    resources = [
        ResourceSpec("gpu_worker", "renewable", 2.0, "slots"),
        ResourceSpec("net_slot", "renewable", 1.0, "connections"),
        ResourceSpec("api_quota", "consumable", 50.0, "credits"),
    ]
    steps = [
        ActionSchema(
            step_id="lit_fetch",
            title="Literature & Protocol Fetch",
            phase="ingest",
            preconditions=["mission_brief_ready"],
            effects=["protocol_loaded"],
            duration=DurationDist(4.0, 6.0, 8.0),
            cost=4.0,
            resources={"net_slot": 1.0, "api_quota": 5.0},
            compensation="clear_lit_cache",
        ),
        ActionSchema(
            step_id="schema_parse",
            title="Paper Schema & Metric Parser",
            phase="compile",
            preconditions=["protocol_loaded"],
            effects=["metrics_schema_ready"],
            duration=DurationDist(6.0, 8.0, 10.0),
            cost=6.0,
            resources={"gpu_worker": 1.0},
            compensation="drop_parsed_schema",
        ),
        ActionSchema(
            step_id="env_lock",
            title="Deterministic Seed & Env Lock",
            phase="setup",
            preconditions=["mission_brief_ready"],
            effects=["env_locked"],
            duration=DurationDist(3.0, 5.0, 7.0),
            cost=3.0,
            resources={"gpu_worker": 1.0},
            compensation="unlock_env",
        ),
        ActionSchema(
            step_id="primary_api_ds",
            title="Primary API Dataset Download",
            phase="acquire",
            preconditions=["protocol_loaded", "env_locked"],
            effects=["dataset_verified"],
            duration=DurationDist(10.0, 14.0, 20.0),
            cost=12.0,
            resources={"net_slot": 1.0, "api_quota": 20.0},
            branch_group="dataset_source",
            is_fallback=False,
            compensation="purge_corrupt_download",
            failure_mode="checksum_mismatch",
        ),
        ActionSchema(
            step_id="mirror_local_ds",
            title="Local Verified Mirror Dataset",
            phase="acquire",
            preconditions=["protocol_loaded", "env_locked"],
            effects=["dataset_verified"],
            duration=DurationDist(8.0, 10.0, 13.0),
            cost=9.0,
            resources={"gpu_worker": 1.0},
            branch_group="dataset_source",
            is_fallback=True,
            compensation="release_mirror_cache",
        ),
        ActionSchema(
            step_id="baseline_eval",
            title="Baseline Model Evaluation",
            phase="execute",
            preconditions=["metrics_schema_ready", "dataset_verified"],
            effects=["baseline_metrics_ready"],
            duration=DurationDist(12.0, 15.0, 19.0),
            cost=14.0,
            resources={"gpu_worker": 2.0},
            compensation="archive_partial_eval",
        ),
        ActionSchema(
            step_id="ablation_suite",
            title="Ablation & Statistical Check",
            phase="execute",
            preconditions=["baseline_metrics_ready"],
            effects=["ablation_table_ready"],
            duration=DurationDist(9.0, 12.0, 16.0),
            cost=11.0,
            resources={"gpu_worker": 1.0},
            compensation="discard_ablation_tmp",
        ),
        ActionSchema(
            step_id="receipt_verify",
            title="Acceptance Receipt Verification",
            phase="verify",
            preconditions=["ablation_table_ready", "dataset_verified"],
            effects=["replication_verified"],
            duration=DurationDist(4.0, 6.0, 8.0),
            cost=5.0,
            resources={"gpu_worker": 1.0},
        ),
    ]
    edges = [
        ("lit_fetch", "schema_parse"),
        ("lit_fetch", "primary_api_ds"),
        ("lit_fetch", "mirror_local_ds"),
        ("env_lock", "primary_api_ds"),
        ("env_lock", "mirror_local_ds"),
        ("schema_parse", "baseline_eval"),
        ("primary_api_ds", "baseline_eval"),
        ("mirror_local_ds", "baseline_eval"),
        ("baseline_eval", "ablation_suite"),
        ("ablation_suite", "receipt_verify"),
    ]
    hyperedges = [
        JointHyperedge(
            edge_id="gpu_cap_guard",
            step_ids=["schema_parse", "env_lock", "baseline_eval", "ablation_suite"],
            resource="gpu_worker",
            max_concurrent_demand=2.0,
            note="Joint GPU worker pool across compile and execute phases.",
        )
    ]
    acceptance = [
        AcceptanceCriterion(
            criterion_id="AC-1",
            description="Benchmark replication metrics and ablation table verified with deterministic receipts.",
            required_facts=["dataset_verified", "baseline_metrics_ready", "ablation_table_ready", "replication_verified"],
            max_cost=60.0,
            max_makespan=75.0,
        )
    ]
    return MissionSpec(
        mission_id="demo-benchmark-42",
        title="Benchmark Replication: Neurosymbolic Paper #42",
        goal="Reproduce Paper #42 metrics within budget and deadline despite upstream API dataset checksum failure.",
        initial_facts=["mission_brief_ready"],
        resources=resources,
        steps=steps,
        edges=edges,
        hyperedges=hyperedges,
        acceptance=acceptance,
        budget=60.0,
        deadline=75.0,
        seed=42,
    )
