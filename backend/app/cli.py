"""Single documented CLI entry point to run each Topic 17 task end-to-end.

Examples (from backend/):
    python -m app.cli rubric
    python -m app.cli ingest ../examples/safe_submission --timeout 30
    python -m app.cli assess ../examples/safe_submission --output-dir ../reports
    python -m app.cli generate-traces --output-dir ../traces
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

from .config import STEP_CAP, TOKEN_BUDGET
from .grading import Grade, get_configured_graders, get_configured_reconciler, grade_panel, validate_grade
from .ingestion import discover_entry, unpack_submission
from .reporting import build_report, save_report
from .rubric_engine import load_rubric
from .sandbox import SandboxUnavailable, run_candidate


def _make_tracer(run_id: str) -> tuple[list[dict[str, Any]], Any]:
    events: list[dict[str, Any]] = []

    def trace(kind: str, **fields: Any) -> None:
        events.append(
            {
                "run_id": run_id,
                "sequence": len(events) + 1,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "type": kind,
                **fields,
            }
        )

    return events, trace


def _prepare_submission(target: Path, tmp_dir: Path) -> Path:
    if target.is_file() and target.suffix.lower() == ".zip":
        return unpack_submission(target, tmp_dir / "repo")
    if target.is_dir():
        return target
    raise SystemExit(f"Submission path must be a directory or .zip file: {target}")


def cmd_rubric(args: argparse.Namespace) -> int:
    rubric = load_rubric(Path(args.file) if args.file else None)
    print(json.dumps(rubric, indent=2))
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory() as td:
        root = _prepare_submission(Path(args.path), Path(td))
        entry = discover_entry(root)
        if args.no_sandbox:
            execution = {"status": "skipped", "command": entry}
        else:
            try:
                execution = run_candidate(root, entry, timeout=args.timeout)
            except SandboxUnavailable as exc:
                execution = {"status": "sandbox_unavailable", "command": entry, "error": str(exc)}
        payload = {"submission": str(args.path), "entry_point": entry, "execution": execution}
        print(json.dumps(payload, indent=2))
    return 0


def cmd_assess(args: argparse.Namespace) -> int:
    run_id = f"cli-{uuid.uuid4().hex[:8]}"
    events, trace = _make_tracer(run_id)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    trace_path = out_dir / f"trace-{run_id}.jsonl"

    with tempfile.TemporaryDirectory() as td:
        root = _prepare_submission(Path(args.path), Path(td))
        trace("ingestion_started", submission=str(args.path))
        entry = discover_entry(root)
        trace("entry_point_detected", command=entry)

        if args.no_sandbox:
            execution: dict[str, Any] = {"status": "skipped", "command": entry}
        else:
            try:
                execution = run_candidate(root, entry, timeout=args.timeout)
            except SandboxUnavailable as exc:
                execution = {"status": "sandbox_unavailable", "error": str(exc)}
                trace("sandbox_unavailable", error=str(exc)[:300])
        trace(
            "sandbox_finished",
            status=execution.get("status"),
            exit_code=execution.get("exit_code"),
            duration_seconds=execution.get("duration_seconds"),
        )

        rubric = load_rubric()
        submission_files = sorted(
            str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()
        )[:200]
        evidence = {"execution": execution, "submission_files": submission_files}
        results: list[dict[str, Any]] = []
        hops_used = 0
        for criterion in rubric["criteria"]:
            if hops_used >= STEP_CAP:
                trace("step_cap_reached", limit=STEP_CAP, hops_used=hops_used)
                break
            item = grade_panel(
                criterion,
                evidence,
                get_configured_graders(),
                reconciler=get_configured_reconciler(),
                trace=lambda kind, cid=criterion["id"], **fields: trace(
                    kind, criterion_id=cid, **fields
                ),
                max_hops=STEP_CAP - hops_used,
            )
            hops_used += item.get("hops_used", 0)
            results.append({"criterion": criterion, **item})

    result, markdown = build_report(
        run_id,
        rubric,
        execution,
        results,
        str(trace_path),
        datetime.now(timezone.utc).isoformat(),
    )
    json_path, md_path = save_report(result, markdown, out_dir)
    trace("report_generated", score=result["total_score"], status=result["status"])
    trace_path.write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "run_id": run_id,
                "status": result["status"],
                "total_score": result["total_score"],
                "max_total": result["max_total"],
                "metrics": result["metrics"],
                "report_json": str(json_path),
                "report_markdown": str(md_path),
                "trace_file": str(trace_path),
            },
            indent=2,
        )
    )
    return 0


def cmd_panel(args: argparse.Namespace) -> int:
    """Run the two-vendor grading panel on one rubric criterion and evidence JSON."""
    rubric = load_rubric()
    criterion = next(
        (c for c in rubric["criteria"] if c["id"] == args.criterion),
        None,
    )
    if criterion is None:
        valid = ", ".join(c["id"] for c in rubric["criteria"])
        raise SystemExit(f"Unknown criterion '{args.criterion}'. Valid IDs: {valid}")
    evidence = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
    events, trace = _make_tracer(f"panel-{uuid.uuid4().hex[:8]}")
    outcome = grade_panel(
        criterion,
        evidence,
        get_configured_graders(),
        reconciler=get_configured_reconciler(),
        trace=trace,
    )
    print(json.dumps({"criterion": criterion, "result": outcome, "trace": events}, indent=2))
    return 0


def cmd_generate_traces(args: argparse.Namespace) -> int:
    """Execute real guardrail code paths to emit auditable structured traces."""
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    # 1. Token budget rejection trace
    events, trace = _make_tracer("trace-budget-rejection")
    criterion = {"id": "multi_model", "name": "Multi-model panel", "weight": 20, "max_score": 20}
    res = grade_panel(criterion, {"blob": "x" * (TOKEN_BUDGET * 4 + 100)}, [], trace=trace)
    assert res["status"] == "budget_rejected"
    p = out_dir / "budget-rejection.json"
    p.write_text(json.dumps(events, indent=2), encoding="utf-8")
    written.append(str(p))

    # 2. Step cap enforcement trace
    events, trace = _make_tracer("trace-step-cap")
    def ok_grader(*_: Any) -> Grade:
        return Grade(15, "ok", ["stdout"], "none", "openai", "mock", 5)
    res = grade_panel(criterion, {"stdout": "ready"}, [ok_grader, ok_grader], trace=trace, max_hops=1)
    assert res["hops_used"] == 1
    p = out_dir / "step-cap.json"
    p.write_text(json.dumps(events, indent=2), encoding="utf-8")
    written.append(str(p))

    # 3. Sandbox timeout trace (simulated subprocess timeout exercising real run_candidate cleanup)
    events, trace = _make_tracer("trace-sandbox-timeout")
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        (repo / "agent.py").write_text("import time; time.sleep(10)\n", encoding="utf-8")

        class HangingProc:
            stdout = io.BytesIO(b"partial output before timeout\n")
            stderr = io.BytesIO(b"")
            timed_out = False

            def wait(self, timeout: float | None = None) -> int:
                if not self.timed_out:
                    self.timed_out = True
                    raise subprocess.TimeoutExpired(["docker"], timeout or 1)
                return -9

            def kill(self) -> None:
                pass

        with (
            patch("app.sandbox.shutil.which", return_value="docker"),
            patch(
                "app.sandbox.subprocess.run",
                return_value=type("Info", (), {"returncode": 0})(),
            ),
            patch("app.sandbox.subprocess.Popen", return_value=HangingProc()),
        ):
            exec_res = run_candidate(repo, ["python", "agent.py"], timeout=1)
        assert exec_res["status"] == "timeout"
        trace("sandbox_finished", **exec_res)
    p = out_dir / "sandbox-timeout.json"
    p.write_text(json.dumps(events, indent=2), encoding="utf-8")
    written.append(str(p))

    # 4. Retry with exponential backoff + quarantined invalid output + reconciliation trace
    events, trace = _make_tracer("trace-retry-quarantine-reconcile")
    attempts = {"openai": 0}

    def flaky_openai(c: dict[str, Any], ev: dict[str, Any]) -> Grade:
        attempts["openai"] += 1
        if attempts["openai"] == 1:
            raise RuntimeError("transient 503 service unavailable")
        return Grade(4.0, "limited evidence", ["stdout"], "add tests", "openai", "gpt-4o-mini", 42)

    def bad_anthropic(c: dict[str, Any], ev: dict[str, Any]) -> Grade:
        return validate_grade(
            {"score": 999, "rationale": "out of bounds", "evidence": [], "remediation": "fix"},
            c,
            "anthropic",
            "claude-3-5-haiku-latest",
            31,
        )

    res = grade_panel(criterion, {"stdout": "ready"}, [flaky_openai, bad_anthropic], trace=trace)
    assert res["status"] == "graded" and res["score"] == 4.0
    p = out_dir / "retry-and-quarantine.json"
    p.write_text(json.dumps(events, indent=2), encoding="utf-8")
    written.append(str(p))

    # 5. Disagreement reconciliation trace
    events, trace = _make_tracer("trace-disagreement-reconciliation")
    def low_g(*_: Any) -> Grade:
        return Grade(4.0, "weak tests", ["stdout"], "add tests", "openai", "gpt-4o-mini", 38)
    def high_g(*_: Any) -> Grade:
        return Grade(18.0, "strong design", ["agent.py"], "document limits", "anthropic", "claude-3-5-haiku-latest", 51)
    def reconciler(*_: Any) -> dict[str, Any]:
        return {
            "score": 12.0,
            "rationale": "Balanced evidence across design and missing tests",
            "evidence": ["agent.py", "stdout"],
            "remediation": "Add automated tests and document edge cases",
        }
    res = grade_panel(criterion, {"stdout": "ready"}, [low_g, high_g], reconciler=reconciler, trace=trace)
    assert res["reconciled"] is True and res["score"] == 12.0
    p = out_dir / "disagreement-reconciliation.json"
    p.write_text(json.dumps(events, indent=2), encoding="utf-8")
    written.append(str(p))

    print(json.dumps({"generated_traces": written}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Assessment Agent CLI (Topic 17)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rubric = sub.add_parser("rubric", help="Validate and display rubric JSON")
    p_rubric.add_argument("--file", help="Optional path to custom rubric JSON")
    p_rubric.set_defaults(func=cmd_rubric)

    p_ingest = sub.add_parser("ingest", help="Inspect, detect entry point, and run submission")
    p_ingest.add_argument("path", help="Path to submission directory or ZIP archive")
    p_ingest.add_argument("--timeout", type=int, default=60)
    p_ingest.add_argument("--no-sandbox", action="store_true")
    p_ingest.set_defaults(func=cmd_ingest)

    p_assess = sub.add_parser("assess", help="Run full Tasks 1-5 assessment pipeline")
    p_assess.add_argument("path", help="Path to submission directory or ZIP archive")
    p_assess.add_argument("--output-dir", default="../reports")
    p_assess.add_argument("--timeout", type=int, default=60)
    p_assess.add_argument("--no-sandbox", action="store_true")
    p_assess.set_defaults(func=cmd_assess)

    p_panel = sub.add_parser("panel", help="Run two-vendor panel on one criterion + evidence JSON")
    p_panel.add_argument("--criterion", default="multi_model", help="Criterion ID from rubric.json")
    p_panel.add_argument("--evidence", required=True, help="Path to evidence JSON file")
    p_panel.set_defaults(func=cmd_panel)

    p_traces = sub.add_parser("generate-traces", help="Generate real guardrail traces")
    p_traces.add_argument("--output-dir", default="../traces")
    p_traces.set_defaults(func=cmd_generate_traces)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
