"""Isolated background worker that executes one assessment run end-to-end."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import REPORTS_DIR, SANDBOX_TIMEOUT, STEP_CAP, TRACES_DIR
from .db import Base, SessionLocal, engine
from .grading import (
    get_configured_graders,
    get_configured_reconciler,
    grade_anthropic,
    grade_openai,
    grade_panel,
)
from .ingestion import discover_entry
from .models import Assessment, Run, TraceEvent
from .reporting import build_report, save_report
from .rubric_engine import load_rubric
from .sandbox import run_candidate

_DEFAULT_OPENAI = grade_openai
_DEFAULT_ANTHROPIC = grade_anthropic

Base.metadata.create_all(engine)


def run_worker(run_id: str) -> None:
    """Execute ingestion, sandbox run, multi-model grading, reporting, and tracing."""
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run:
            return
        run.status = "running"
        run.started_at = datetime.now(timezone.utc)
        db.commit()

        seq = 0
        TRACES_DIR.mkdir(parents=True, exist_ok=True)
        trace_path = TRACES_DIR / f"{run_id}.jsonl"

        def trace(kind: str, **fields: Any) -> None:
            nonlocal seq
            seq += 1
            event = {
                "run_id": run_id,
                "sequence": seq,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "type": kind,
                **fields,
            }
            db.add(
                TraceEvent(
                    run_id=run_id,
                    sequence=seq,
                    event_type=kind,
                    event_json=json.dumps(event, ensure_ascii=False),
                )
            )
            with trace_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
            db.commit()

        try:
            assessment = db.get(Assessment, run.assessment_id)
            if not assessment:
                raise RuntimeError(f"Assessment '{run.assessment_id}' not found")
            root = Path(assessment.submission_path)
            trace("ingestion_started", submission_name=assessment.name)
            command = discover_entry(root)
            trace("entry_point_detected", command=command)

            cfg = json.loads(run.config_json or "{}")
            timeout = max(1, min(SANDBOX_TIMEOUT, int(cfg.get("timeout", SANDBOX_TIMEOUT))))
            try:
                execution = run_candidate(root, command, timeout)
            except Exception as exc:
                execution = {"status": "sandbox_unavailable", "error": str(exc)}
                trace("sandbox_unavailable", error=str(exc)[:300])
            trace(
                "sandbox_finished",
                status=execution.get("status"),
                exit_code=execution.get("exit_code"),
                duration_seconds=execution.get("duration_seconds"),
            )

            rubric = load_rubric()
            run.rubric_version = rubric["version"]
            submission_files = sorted(
                str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()
            )[:200]
            evidence = {"execution": execution, "submission_files": submission_files}

            results: list[dict[str, Any]] = []
            graders = (
                [grade_openai, grade_anthropic]
                if (
                    grade_openai is not _DEFAULT_OPENAI
                    or grade_anthropic is not _DEFAULT_ANTHROPIC
                )
                else get_configured_graders()
            )
            reconciler = get_configured_reconciler()
            hops_used = 0
            for criterion in rubric["criteria"]:
                if hops_used >= STEP_CAP:
                    trace("step_cap_reached", limit=STEP_CAP, hops_used=hops_used)
                    break
                trace("criterion_grading_started", criterion_id=criterion["id"])
                item = grade_panel(
                    criterion,
                    evidence,
                    graders,
                    reconciler=reconciler,
                    trace=lambda kind, cid=criterion["id"], **fields: trace(
                        kind, criterion_id=cid, **fields
                    ),
                    max_hops=STEP_CAP - hops_used,
                )
                hops_used += item.get("hops_used", 0)
                if item.get("error") and "unresolved" in item["status"]:
                    trace(
                        "quarantined_or_unresolved_grade",
                        criterion_id=criterion["id"],
                        error=item["error"],
                    )
                trace(
                    "criterion_grading_finished",
                    criterion_id=criterion["id"],
                    status=item["status"],
                    score=item.get("score"),
                    providers=len(item.get("grades", [])),
                    hops_used=item.get("hops_used", 0),
                )
                results.append({"criterion": criterion, **item})

            result, markdown = build_report(
                run_id,
                rubric,
                execution,
                results,
                str(trace_path),
                datetime.now(timezone.utc).isoformat(),
            )
            save_report(result, markdown, REPORTS_DIR)
            run.result_json = json.dumps(result, ensure_ascii=False)
            run.report_markdown = markdown
            run.status = result["status"]
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
            trace(
                "report_generated",
                score=result["total_score"],
                status=run.status,
                metrics=result["metrics"],
            )
        except Exception as exc:
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {str(exc)[:500]}"
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
            trace("run_failed", error=run.error)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m app.worker RUN_ID")
    run_worker(sys.argv[1])
