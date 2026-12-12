"""Formatters: quirky terminal output, JSON, JSON-LD, Markdown, and dark-mode HTML Gantt & Plan-Diff Dossier."""

from __future__ import annotations

import html
import json
from dataclasses import asdict
from typing import Any

from .engine import ExecutionResult, ScheduleResult


def _ansi(text: str, code: str, no_color: bool) -> str:
    if no_color:
        return text
    return f"\033[{code}m{text}\033[0m"


def execution_to_dict(result: ExecutionResult) -> dict[str, Any]:
    return {
        "mission_id": result.mission_id,
        "title": result.title,
        "status": result.status,
        "dry_run": result.dry_run,
        "plan_digest": result.plan_digest,
        "step_statuses": result.step_statuses,
        "schedule_before": asdict(result.schedule_before),
        "schedule_after": asdict(result.schedule_after),
        "plan_diff": asdict(result.plan_diff) if result.plan_diff else None,
        "acceptance_receipts": result.acceptance_receipts,
        "chain_verified": result.chain_verified,
        "event_count": len(result.events),
    }


def execution_to_jsonld(result: ExecutionResult) -> dict[str, Any]:
    return {
        "@context": {
            "@vocab": "https://schema.org/",
            "prov": "http://www.w3.org/ns/prov#",
            "mi": "https://himanshu5trpth.github.io/mission-improbable/ns#",
        },
        "@type": "mi:MissionExecutionDossier",
        "@id": f"urn:mission-improbable:{result.mission_id}",
        "name": result.title,
        "mi:status": result.status,
        "mi:planDigest": result.plan_digest,
        "mi:chainVerified": result.chain_verified,
        "mi:makespanMinutes": result.schedule_after.makespan,
        "mi:totalCost": result.schedule_after.total_cost,
        "mi:criticalPath": result.schedule_after.critical_path,
        "mi:planDiff": asdict(result.plan_diff) if result.plan_diff else None,
        "mi:acceptanceReceipts": result.acceptance_receipts,
        "prov:wasGeneratedBy": "mission-improbable/0.1.0",
    }


def format_execution_text(result: ExecutionResult, no_color: bool = False) -> str:
    lines: list[str] = []
    badge = _ansi(f"[{result.status}]", "1;32" if "COMPLETED" in result.status else "1;31", no_color)
    mode = "DRY-RUN" if result.dry_run else "LIVE"
    lines.append(_ansi(f"MISSION IMPROBABLE // {result.title}", "1;36", no_color) + f"  {badge} ({mode})")
    lines.append(f"Mission ID: {result.mission_id} | Digest: {result.plan_digest[:12]}... | Hash-Chain: {'VERIFIED' if result.chain_verified else 'BROKEN'}")
    lines.append("")

    if result.plan_diff:
        pd = result.plan_diff
        lines.append(_ansi("Plan B Factory // Local Subgraph Repair", "1;33", no_color))
        lines.append(f"  Failure:   {pd.failed_step} -> {pd.failure_reason}")
        lines.append(f"  Fallback:  {pd.fallback_step} (swapped cleanly; zero wasted upstream work)")
        lines.append(f"  Preserved: {', '.join(pd.preserved_steps) if pd.preserved_steps else 'none'}")
        lines.append(f"  Makespan:  {pd.makespan_before}m -> {pd.makespan_after}m | Cost: {pd.cost_before} -> {pd.cost_after}")
        lines.append("")

    lines.append(_ansi("Active RCPSP Schedule", "1;34", no_color))
    lines.append("  STEP ID           START    END     DUR   COST  CRITICAL  STATUS")
    for sid in result.schedule_after.topo_order:
        st = result.schedule_after.steps[sid]
        crit = "*" if st.critical else " "
        status_str = result.step_statuses.get(sid, "PENDING")
        lines.append(
            f"  {sid:<16} {st.start_t:>5.1f}m  {st.end_t:>5.1f}m  {st.duration_t:>4.1f}m  {st.cost:>5.1f}     {crit}     {status_str}"
        )
    lines.append("")
    lines.append(
        f"Critical Path: {' -> '.join(result.schedule_after.critical_path)} "
        f"(Makespan: {result.schedule_after.makespan}m | Cost: {result.schedule_after.total_cost})"
    )
    lines.append("")
    lines.append(_ansi("Acceptance Receipts", "1;32", no_color))
    for r in result.acceptance_receipts:
        mark = "PASS" if r["passed"] else "FAIL"
        lines.append(f"  [{mark}] {r['criterion_id']}: {r['description']}")
    return "\n".join(lines)


def format_execution_markdown(result: ExecutionResult) -> str:
    lines = [
        f"# Mission Dossier: {result.title}",
        "",
        f"- **Mission ID**: `{result.mission_id}`",
        f"- **Status**: `{result.status}` ({'dry-run' if result.dry_run else 'live'})",
        f"- **Plan Digest**: `{result.plan_digest[:16]}...`",
        f"- **Hash-Chain Verified**: `{result.chain_verified}`",
        f"- **Makespan / Cost**: `{result.schedule_after.makespan}m` / `{result.schedule_after.total_cost}`",
        "",
    ]
    if result.plan_diff:
        pd = result.plan_diff
        lines += [
            "## Plan-Diff Repair Summary",
            "",
            f"- **Failed Step**: `{pd.failed_step}` (`{pd.failure_reason}`)",
            f"- **Fallback Branch**: `{pd.fallback_step}`",
            f"- **Preserved Milestones**: {', '.join(f'`{s}`' for s in pd.preserved_steps)}",
            f"- **Makespan Shift**: `{pd.makespan_before}m` -> `{pd.makespan_after}m`",
            f"- **Cost Shift**: `{pd.cost_before}` -> `{pd.cost_after}`",
            "",
        ]
    lines += [
        "## Scheduled Steps",
        "",
        "| Step | Start | End | Cost | Critical | Status |",
        "| --- | ---: | ---: | ---: | :---: | --- |",
    ]
    for sid in result.schedule_after.topo_order:
        st = result.schedule_after.steps[sid]
        lines.append(
            f"| `{sid}` | {st.start_t:.1f}m | {st.end_t:.1f}m | {st.cost:.1f} | "
            f"{'Yes' if st.critical else 'No'} | `{result.step_statuses.get(sid, 'PENDING')}` |"
        )
    lines += ["", "## Acceptance Receipts", ""]
    for r in result.acceptance_receipts:
        lines.append(f"- **{'PASS' if r['passed'] else 'FAIL'}** `{r['criterion_id']}`: {r['description']}")
    return "\n".join(lines)


def _render_gantt_svg(sched: ScheduleResult, step_statuses: dict[str, str], failed_step: str | None = None) -> str:
    max_t = max(sched.makespan, 1.0)
    bar_h = 24
    row_gap = 10
    left_pad = 155
    right_pad = 30
    top_pad = 28
    width = 760
    chart_w = width - left_pad - right_pad
    rows = sched.topo_order
    height = top_pad + len(rows) * (bar_h + row_gap) + 28

    parts = [
        f'<svg viewBox="0 0 {width} {height}" class="gantt-svg" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="10" fill="#0d1117"/>',
    ]
    # Grid ticks
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        x = left_pad + frac * chart_w
        t_val = round(frac * max_t, 1)
        parts.append(f'<line x1="{x:.1f}" y1="{top_pad - 6}" x2="{x:.1f}" y2="{height - 20}" stroke="#21262d" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{x:.1f}" y="18" fill="#8b949e" font-size="11" text-anchor="middle">{t_val}m</text>')

    for idx, sid in enumerate(rows):
        st = sched.steps[sid]
        y = top_pad + idx * (bar_h + row_gap)
        x = left_pad + (st.start_t / max_t) * chart_w
        w = max(8.0, ((st.end_t - st.start_t) / max_t) * chart_w)
        status = step_statuses.get(sid, "PENDING")
        if sid == failed_step or "FAILED" in status or "HALTED" in status:
            color = "#ff6b6b"
        elif st.is_fallback:
            color = "#2ec4b6"
        elif st.critical:
            color = "#ffd166"
        else:
            color = "#58a6ff"

        label = html.escape(sid)
        parts.append(f'<text x="{left_pad - 10}" y="{y + 16}" fill="#c9d1d9" font-size="12" text-anchor="end">{label}</text>')
        parts.append(
            f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="{bar_h}" rx="5" fill="{color}" fill-opacity="0.88" '
            f'data-step="{label}" class="gantt-bar"/>'
        )
        parts.append(
            f'<text x="{x + 6:.1f}" y="{y + 16}" fill="#0d1117" font-size="11" font-weight="700">'
            f'{st.start_t:.0f}-{st.end_t:.0f}m</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


def format_execution_html(result: ExecutionResult) -> str:
    """Self-contained dark-mode interactive HTML Gantt & Plan-Diff Repair Dossier."""
    title_esc = html.escape(result.title)
    diff = result.plan_diff
    gantt_after = _render_gantt_svg(result.schedule_after, result.step_statuses)
    gantt_before = _render_gantt_svg(
        result.schedule_before,
        {s: ("FAILED" if diff and s == diff.failed_step else "PLANNED") for s in result.schedule_before.topo_order},
        failed_step=diff.failed_step if diff else None,
    )

    step_rows = []
    for sid in result.schedule_after.topo_order:
        st = result.schedule_after.steps[sid]
        status = result.step_statuses.get(sid, "PENDING")
        tag = "fallback" if st.is_fallback else ("critical" if st.critical else "nominal")
        step_rows.append(
            f'<tr data-tag="{tag}">'
            f'<td><code>{html.escape(sid)}</code></td>'
            f'<td>{html.escape(st.title)}</td>'
            f'<td>{st.start_t:.1f}m &rarr; {st.end_t:.1f}m</td>'
            f'<td>{st.cost:.1f}</td>'
            f'<td>{st.slack:.1f}m</td>'
            f'<td><span class="pill pill-{tag}">{html.escape(status)}</span></td>'
            f"</tr>"
        )

    receipt_items = "".join(
        f'<div class="receipt {"ok" if r["passed"] else "bad"}">'
        f'<strong>{html.escape(r["criterion_id"])}</strong>: {html.escape(r["description"])} '
        f'<span class="badge">{"VERIFIED" if r["passed"] else "FAILED"}</span></div>'
        for r in result.acceptance_receipts
    )

    diff_card = ""
    if diff:
        preserved = ", ".join(f"<code>{html.escape(s)}</code>" for s in diff.preserved_steps) or "None"
        diff_card = f"""
        <section class="card diff-card">
          <h2>Local Subgraph Repair (Plan-Diff)</h2>
          <div class="grid-4">
            <div class="metric"><div class="label">Failed Node</div><div class="val coral">{html.escape(diff.failed_step)}</div><div class="sub">{html.escape(diff.failure_reason)}</div></div>
            <div class="metric"><div class="label">Fallback Branch</div><div class="val teal">{html.escape(diff.fallback_step)}</div><div class="sub">Zero wasted upstream work</div></div>
            <div class="metric"><div class="label">Makespan Shift</div><div class="val amber">{diff.makespan_before:.1f}m &rarr; {diff.makespan_after:.1f}m</div><div class="sub">Within deadline: {diff.within_deadline}</div></div>
            <div class="metric"><div class="label">Cost Shift</div><div class="val teal">{diff.cost_before:.1f} &rarr; {diff.cost_after:.1f}</div><div class="sub">Within budget: {diff.within_budget}</div></div>
          </div>
          <p class="preserved">Preserved Completed Milestones: {preserved}</p>
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{title_esc} — Mission Improbable Dossier</title>
<style>
  :root {{ --bg:#0d1117; --card:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --coral:#ff6b6b; --teal:#2ec4b6; --amber:#ffd166; --blue:#58a6ff; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:24px; background:var(--bg); color:var(--text); font-family:ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif; line-height:1.5; }}
  .wrap {{ max-width:1040px; margin:0 auto; }}
  header {{ display:flex; justify-content:space-between; align-items:flex-end; border-bottom:1px solid var(--border); padding-bottom:16px; margin-bottom:20px; }}
  h1 {{ margin:0; font-size:1.6rem; color:var(--text); }}
  .subtitle {{ color:var(--muted); font-size:0.9rem; margin-top:4px; }}
  .status-pill {{ background:#1f6feb33; color:var(--teal); border:1px solid var(--teal); padding:6px 12px; border-radius:999px; font-weight:700; font-size:0.85rem; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px; margin-bottom:18px; }}
  h2 {{ margin:0 0 12px 0; font-size:1.1rem; color:var(--amber); }}
  .grid-4 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; }}
  .metric {{ background:#0d1117; border:1px solid var(--border); border-radius:8px; padding:12px; }}
  .metric .label {{ color:var(--muted); font-size:0.78rem; text-transform:uppercase; letter-spacing:0.05em; }}
  .metric .val {{ font-size:1.2rem; font-weight:700; margin:4px 0; }}
  .metric .sub {{ color:var(--muted); font-size:0.8rem; }}
  .coral {{ color:var(--coral); }} .teal {{ color:var(--teal); }} .amber {{ color:var(--amber); }}
  .tabs {{ display:flex; gap:8px; margin-bottom:12px; flex-wrap:wrap; }}
  button {{ background:#21262d; color:var(--text); border:1px solid var(--border); border-radius:8px; padding:6px 12px; cursor:pointer; font-size:0.85rem; }}
  button.active {{ background:var(--teal); color:#0d1117; font-weight:700; border-color:var(--teal); }}
  .gantt-svg {{ width:100%; height:auto; display:block; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.9rem; }}
  th,td {{ text-align:left; padding:9px 10px; border-bottom:1px solid var(--border); }}
  th {{ color:var(--muted); font-weight:600; }}
  .pill {{ padding:3px 8px; border-radius:6px; font-size:0.78rem; font-weight:600; background:#21262d; }}
  .pill-fallback {{ color:var(--teal); border:1px solid var(--teal); }}
  .pill-critical {{ color:var(--amber); border:1px solid var(--amber); }}
  .pill-nominal {{ color:var(--blue); border:1px solid var(--blue); }}
  .receipt {{ padding:10px 12px; border-radius:8px; margin-bottom:8px; border:1px solid var(--border); display:flex; justify-content:space-between; align-items:center; }}
  .receipt.ok {{ border-left:4px solid var(--teal); }} .receipt.bad {{ border-left:4px solid var(--coral); }}
  .badge {{ font-weight:700; font-size:0.8rem; color:var(--teal); }}
  .hidden {{ display:none; }}
  .preserved {{ margin-top:12px; margin-bottom:0; color:var(--text); }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>{title_esc}</h1>
      <div class="subtitle">Mission ID: <code>{html.escape(result.mission_id)}</code> &middot; Digest: <code>{result.plan_digest[:12]}...</code> &middot; Hash-Chain: {"VERIFIED" if result.chain_verified else "BROKEN"}</div>
    </div>
    <div class="status-pill">{html.escape(result.status)}</div>
  </header>

  {diff_card}

  <section class="card">
    <h2>Interactive RCPSP Gantt Timeline</h2>
    <div class="tabs">
      <button id="btn-after" class="active" onclick="showGantt('after')">Repaired Active Schedule ({result.schedule_after.makespan:.1f}m)</button>
      <button id="btn-before" onclick="showGantt('before')">Original Baseline Plan ({result.schedule_before.makespan:.1f}m)</button>
    </div>
    <div id="gantt-after">{gantt_after}</div>
    <div id="gantt-before" class="hidden">{gantt_before}</div>
  </section>

  <section class="card">
    <h2>Step Execution &amp; Criticality</h2>
    <div class="tabs">
      <button class="active" onclick="filterRows('all', this)">All Steps</button>
      <button onclick="filterRows('critical', this)">Critical Path</button>
      <button onclick="filterRows('fallback', this)">Fallback Branch</button>
    </div>
    <table>
      <thead><tr><th>Step ID</th><th>Title</th><th>Window</th><th>Cost</th><th>Slack</th><th>Status</th></tr></thead>
      <tbody id="step-tbody">
        {"".join(step_rows)}
      </tbody>
    </table>
  </section>

  <section class="card">
    <h2>Acceptance Receipts</h2>
    {receipt_items}
  </section>
</div>
<script>
function showGantt(which) {{
  document.getElementById('gantt-after').classList.toggle('hidden', which !== 'after');
  document.getElementById('gantt-before').classList.toggle('hidden', which !== 'before');
  document.getElementById('btn-after').classList.toggle('active', which === 'after');
  document.getElementById('btn-before').classList.toggle('active', which === 'before');
}}
function filterRows(tag, btn) {{
  btn.parentElement.querySelectorAll('button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('#step-tbody tr').forEach(tr => {{
    tr.style.display = (tag === 'all' || tr.dataset.tag === tag) ? '' : 'none';
  }});
}}
</script>
</body>
</html>
"""


def format_report(result: ExecutionResult, fmt: str = "text", no_color: bool = False) -> str:
    fmt = fmt.lower()
    if fmt == "text":
        return format_execution_text(result, no_color=no_color)
    if fmt == "json":
        return json.dumps(execution_to_dict(result), indent=2)
    if fmt == "jsonld":
        return json.dumps(execution_to_jsonld(result), indent=2)
    if fmt == "markdown":
        return format_execution_markdown(result)
    if fmt == "html":
        return format_execution_html(result)
    raise ValueError(f"Unsupported format '{fmt}'. Choose from text, json, jsonld, markdown, html.")
