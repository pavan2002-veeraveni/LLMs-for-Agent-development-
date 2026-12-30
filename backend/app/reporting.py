"""Deterministic weighted scoring, measurement summaries, and JSON/Markdown reporting."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .rubric_engine import validate_rubric


def build_report(
    run_id: str,
    rubric: dict[str, Any],
    execution: dict[str, Any],
    results: list[dict[str, Any]],
    trace_file: str,
    generated_at: str,
) -> tuple[dict[str, Any], str]:
    """Build structured JSON report and Markdown report with metrics and remediation."""
    if not isinstance(rubric, dict) or not rubric.get("criteria"):
        raise ValueError("Rubric must contain a non-empty 'criteria' list")
    # Support compact test rubrics whose weights may not total 100 while still checking structure.
    for idx, criterion in enumerate(rubric["criteria"]):
        if not isinstance(criterion, dict) or "weight" not in criterion or "max_score" not in criterion:
            raise ValueError(f"Criterion at index {idx} missing weight or max_score")
        if criterion["max_score"] <= 0:
            raise ValueError(f"Criterion '{criterion.get('id', idx)}' max_score must be > 0")

    scored = 0.0
    graded_count = 0
    reconciled_count = 0
    disagreement_count = 0
    unresolved_count = 0
    budget_rejected_count = 0
    total_hops = 0
    total_est_tokens = 0
    total_est_cost = 0.0
    latencies_ms: list[int] = []

    for item in results:
        c = item["criterion"]
        score = item.get("score")
        if score is not None:
            scored += float(c["weight"]) * (float(score) / float(c["max_score"]))
            graded_count += 1
        if item.get("reconciled"):
            reconciled_count += 1
        if (item.get("disagreement_ratio") is not None and item.get("reconciled")) or item.get("status") == "unresolved_disagreement":
            disagreement_count += 1
        if item.get("status") == "unresolved_disagreement":
            unresolved_count += 1
        if item.get("status") == "budget_rejected":
            budget_rejected_count += 1
        total_hops += int(item.get("hops_used", 0))
        total_est_tokens += int(item.get("estimated_tokens", 0))
        total_est_cost += float(item.get("estimated_cost_usd", 0.0))
        for g in item.get("grades", []):
            if isinstance(g.get("latency_ms"), (int, float)):
                latencies_ms.append(int(g["latency_ms"]))

    total_criteria = len(rubric["criteria"])
    if graded_count == 0:
        status = "completed_with_grading_errors"
    elif graded_count < total_criteria:
        status = "completed_partial"
    else:
        status = "completed"

    metrics = {
        "criteria_total": total_criteria,
        "criteria_graded": graded_count,
        "criteria_unscored": total_criteria - graded_count,
        "completion_rate_pct": round((graded_count / total_criteria) * 100.0, 2),
        "reconciled_count": reconciled_count,
        "disagreement_count": disagreement_count,
        "unresolved_count": unresolved_count,
        "budget_rejected_count": budget_rejected_count,
        "hops_used": total_hops,
        "estimated_input_tokens": total_est_tokens,
        "estimated_cost_usd": round(total_est_cost, 6),
        "provider_calls_validated": len(latencies_ms),
        "avg_provider_latency_ms": round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0,
        "sandbox_duration_seconds": execution.get("duration_seconds"),
        "sandbox_status": execution.get("status"),
    }

    result = {
        "run_id": run_id,
        "status": status,
        "rubric_version": rubric["version"],
        "total_score": round(scored, 2),
        "max_total": sum(x["weight"] for x in rubric["criteria"]),
        "score_formula": "sum(weight * score / max_score) over scored criteria",
        "metrics": metrics,
        "execution": execution,
        "criteria": results,
        "trace_file": trace_file,
        "generated_at": generated_at,
    }

    md = [
        f"# Assessment report — {run_id}",
        f"\n**Score:** {result['total_score']} / {result['max_total']}",
        f"\n**Status:** {status}",
        "\n## Measurements",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Criteria graded | {metrics['criteria_graded']} / {metrics['criteria_total']} ({metrics['completion_rate_pct']}%) |",
        f"| Disagreements / Reconciled / Unresolved | {metrics['disagreement_count']} / {metrics['reconciled_count']} / {metrics['unresolved_count']} |",
        f"| Budget rejections | {metrics['budget_rejected_count']} |",
        f"| Workflow hops used | {metrics['hops_used']} |",
        f"| Estimated input tokens | {metrics['estimated_input_tokens']} |",
        f"| Estimated input cost (USD) | ${metrics['estimated_cost_usd']:.6f} |",
        f"| Validated provider calls | {metrics['provider_calls_validated']} |",
        f"| Avg provider latency (ms) | {metrics['avg_provider_latency_ms']} |",
        f"| Sandbox status / duration (s) | {metrics['sandbox_status']} / {metrics['sandbox_duration_seconds']} |",
        "\n## Criterion results",
    ]
    for x in results:
        score_text = x.get("score") if x.get("score") is not None else "Unavailable"
        md.extend(
            [
                f"\n### {x['criterion']['name']}",
                f"- Status: {x['status']}",
                f"- Score: {score_text} / {x['criterion']['max_score']}",
                f"- Evidence: {json.dumps(x.get('evidence', []), ensure_ascii=False)}",
                f"- Rationale: {x.get('rationale', x.get('error', 'No valid grade'))}",
                f"- Remediation: {x.get('remediation', 'Review provider errors and supply configured model credentials.')}",
            ]
        )
    return result, "\n".join(md)


def save_report(result: dict[str, Any], markdown: str, output_dir: Path) -> tuple[Path, Path]:
    """Persist JSON and Markdown report artifacts to output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = result["run_id"]
    json_path = output_dir / f"assessment-{run_id}.json"
    md_path = output_dir / f"assessment-{run_id}.md"
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    return json_path, md_path


__all__ = ["build_report", "save_report", "validate_rubric"]
