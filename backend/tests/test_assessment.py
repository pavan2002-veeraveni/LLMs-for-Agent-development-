"""Comprehensive test suite covering Topic 17 Tasks 1-5, guardrails, API, worker, and CLI."""

from __future__ import annotations

import io
import json
import re
import stat
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.config import TOKEN_BUDGET
from app.db import SessionLocal
from app.grading import (
    Grade,
    ProviderError,
    _extract_json_object,
    estimate_tokens,
    get_configured_graders,
    get_configured_reconciler,
    grade_anthropic,
    grade_openai,
    grade_opensource,
    grade_panel,
    reconcile_openai,
    reconcile_opensource,
    validate_grade,
)
from app.ingestion import IngestionError, discover_entry, unpack_submission
from app.main import app
from app.models import Assessment, Run, TraceEvent
from app.reporting import build_report, save_report
from app.rubric_engine import RubricError, load_rubric, validate_rubric
from app.sandbox import MAX_OUTPUT_BYTES, SandboxUnavailable, run_candidate
from app.worker import run_worker


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def _zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Task 1 — Ingestion & Sandbox
# ---------------------------------------------------------------------------

def test_ingestion_discovers_python_and_rejects_traversal(tmp_path: Path) -> None:
    good = _make_zip(tmp_path / "good.zip", {"agent.py": 'print("hi")\n'})
    root = unpack_submission(good, tmp_path / "repo")
    assert discover_entry(root) == ["python", "agent.py"]

    bad = _make_zip(tmp_path / "bad.zip", {"../escape.py": "x"})
    with pytest.raises(IngestionError, match="Unsafe archive path"):
        unpack_submission(bad, tmp_path / "unsafe")


def test_ingestion_discovers_js_case_insensitive(tmp_path: Path) -> None:
    repo = tmp_path / "js_repo"
    repo.mkdir()
    (repo / "runner.JS").write_text('console.log("ok");\n', encoding="utf-8")
    assert discover_entry(repo) == ["node", "runner.JS"]


def test_ingestion_rejects_empty_zip_symlink_and_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w"):
        pass
    with pytest.raises(IngestionError, match="empty"):
        unpack_submission(empty, tmp_path / "empty_out")

    sym = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym, "w") as zf:
        info = zipfile.ZipInfo("evil.py")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(IngestionError, match="Unsafe archive path"):
        unpack_submission(sym, tmp_path / "sym_out")

    monkeypatch.setattr("app.ingestion.MAX_ARCHIVE_FILES", 2)
    many = _make_zip(tmp_path / "many.zip", {"a.py": "1", "b.py": "2", "c.py": "3"})
    with pytest.raises(IngestionError, match="too many files"):
        unpack_submission(many, tmp_path / "many_out")

    monkeypatch.setattr("app.ingestion.MAX_ARCHIVE_FILES", 100)
    monkeypatch.setattr("app.ingestion.MAX_UNPACKED_BYTES", 5)
    big = _make_zip(tmp_path / "big.zip", {"a.py": "0123456789"})
    with pytest.raises(IngestionError, match="size limit"):
        unpack_submission(big, tmp_path / "big_out")


def test_discover_entry_fails_when_no_supported_script(tmp_path: Path) -> None:
    repo = tmp_path / "docs_only"
    repo.mkdir()
    (repo / "README.md").write_text("hello", encoding="utf-8")
    with pytest.raises(IngestionError, match="No supported"):
        discover_entry(repo)


def test_sandbox_fails_closed_when_docker_missing_or_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("app.sandbox.shutil.which", lambda _: None)
    with pytest.raises(SandboxUnavailable, match="not found"):
        run_candidate(tmp_path, ["python", "agent.py"])

    monkeypatch.setattr("app.sandbox.shutil.which", lambda _: "docker")
    monkeypatch.setattr(
        "app.sandbox.subprocess.run",
        lambda *a, **k: type("Info", (), {"returncode": 1})(),
    )
    with pytest.raises(SandboxUnavailable, match="daemon is unavailable"):
        run_candidate(tmp_path, ["python", "agent.py"])

    with pytest.raises(ValueError, match="greater than zero"):
        run_candidate(tmp_path, ["python", "agent.py"], timeout=0)


def test_sandbox_success_enforces_isolation_flags(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = io.BytesIO(b"hello")
        stderr = io.BytesIO(b"")

        def wait(self, timeout=None):
            return 0

    def fake_run(args, **kwargs):
        calls.append(args)
        return type("Info", (), {"returncode": 0})()

    monkeypatch.setattr("app.sandbox.shutil.which", lambda _: "docker")
    monkeypatch.setattr("app.sandbox.subprocess.run", fake_run)
    monkeypatch.setattr(
        "app.sandbox.subprocess.Popen",
        lambda args, **kwargs: (calls.append(args) or Done()),
    )
    result = run_candidate(tmp_path, ["python", "agent.py"])
    assert result["status"] == "completed"
    docker_args = calls[1]
    for flag in (
        "--rm",
        "--network=none",
        "--read-only",
        "--memory=256m",
        "--cpus=1",
        "--pids-limit=64",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
    ):
        assert flag in docker_args, f"Missing sandbox flag: {flag}"


def test_sandbox_timeout_cleans_up_container(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run_calls: list[list[str]] = []

    class Proc:
        stdout = io.BytesIO(b"partial")
        stderr = io.BytesIO(b"")
        did_timeout = False

        def wait(self, timeout=None):
            if not self.did_timeout:
                self.did_timeout = True
                raise subprocess.TimeoutExpired(["docker"], timeout)
            return -9

        def kill(self):
            pass

    def fake_run(args, **kwargs):
        run_calls.append(args)
        return type("Info", (), {"returncode": 0})()

    monkeypatch.setattr("app.sandbox.shutil.which", lambda _: "docker")
    monkeypatch.setattr("app.sandbox.subprocess.run", fake_run)
    monkeypatch.setattr("app.sandbox.subprocess.Popen", lambda *a, **k: Proc())
    result = run_candidate(tmp_path, ["python", "agent.py"], timeout=2)
    assert result["status"] == "timeout"
    assert result["timeout_seconds"] == 2
    assert any(cmd[:3] == ["docker", "rm", "-f"] for cmd in run_calls)


def test_sandbox_enforces_output_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    killed = {"flag": False}

    class NoisyProc:
        returncode = -9
        stdout = io.BytesIO(b"A" * (MAX_OUTPUT_BYTES + 10_000))
        stderr = io.BytesIO(b"")

        def wait(self, timeout=None):
            return -9

        def kill(self):
            killed["flag"] = True

    monkeypatch.setattr("app.sandbox.shutil.which", lambda _: "docker")
    monkeypatch.setattr(
        "app.sandbox.subprocess.run",
        lambda *a, **k: type("Info", (), {"returncode": 0})(),
    )
    monkeypatch.setattr("app.sandbox.subprocess.Popen", lambda *a, **k: NoisyProc())
    result = run_candidate(tmp_path, ["python", "agent.py"], timeout=5)
    assert result["status"] == "output_limit"
    assert killed["flag"] is True


# ---------------------------------------------------------------------------
# Task 2 — Rubric Engine
# ---------------------------------------------------------------------------

def test_load_default_rubric_is_valid_and_totals_100() -> None:
    rubric = load_rubric()
    assert rubric["version"] == "1.0"
    assert len(rubric["criteria"]) == 5
    assert sum(c["weight"] for c in rubric["criteria"]) == 100


def test_validate_rubric_rejects_invalid_definitions(tmp_path: Path) -> None:
    bad_weight = {
        "version": "1.0",
        "name": "Bad",
        "criteria": [
            {"id": "a", "name": "A", "weight": 60, "max_score": 10, "description": "desc"}
        ],
    }
    with pytest.raises(RubricError, match="sum to 100"):
        validate_rubric(bad_weight)

    dup_id = {
        "version": "1.0",
        "name": "Dup",
        "criteria": [
            {"id": "a", "name": "A", "weight": 50, "max_score": 10, "description": "d1"},
            {"id": "a", "name": "B", "weight": 50, "max_score": 10, "description": "d2"},
        ],
    }
    with pytest.raises(RubricError, match="Duplicate"):
        validate_rubric(dup_id)

    bad_max = {
        "version": "1.0",
        "name": "BadMax",
        "criteria": [
            {"id": "a", "name": "A", "weight": 100, "max_score": 0, "description": "d"}
        ],
    }
    with pytest.raises(RubricError, match="max_score"):
        validate_rubric(bad_max)

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(RubricError, match="Invalid JSON"):
        load_rubric(corrupt)

    with pytest.raises(RubricError, match="Could not read"):
        load_rubric(tmp_path / "missing.json")


# ---------------------------------------------------------------------------
# Task 3 — Multi-Model Panel & Validation
# ---------------------------------------------------------------------------

def test_panel_averages_agreeing_vendors_and_preserves_grades() -> None:
    c = {"id": "x", "name": "X", "weight": 20, "max_score": 10}
    g1 = lambda *_: Grade(8.0, "solid", ["stdout"], "none", "openai", "gpt-4o-mini", 100)
    g2 = lambda *_: Grade(9.0, "great", ["agent.py"], "none", "anthropic", "claude-3-5-haiku-latest", 120)
    out = grade_panel(c, {"stdout": "ok"}, [g1, g2], threshold=0.2)
    assert out["status"] == "graded"
    assert out["reconciled"] is False
    assert out["score"] == 8.5
    assert len(out["grades"]) == 2
    assert set(out["evidence"]) == {"stdout", "agent.py"}


def test_panel_reconciles_disagreement_and_preserves_grades() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    events: list[str] = []
    first = lambda *_: Grade(2, "low", [], "improve", "openai", "a-model", 10)
    second = lambda *_: Grade(9, "high", [], "improve", "anthropic", "b-model", 20)
    reconcile = lambda *_: {
        "score": 6,
        "rationale": "balanced",
        "evidence": ["trace"],
        "remediation": "improve",
    }
    out = grade_panel(
        c, {}, [first, second], reconcile, threshold=0.2, trace=lambda k, **_: events.append(k)
    )
    assert out["reconciled"] and out["score"] == 6 and len(out["grades"]) == 2
    assert "reconciliation_started" in events and "reconciliation_completed" in events


def test_panel_unresolved_disagreement_without_or_failing_reconciler() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    first = lambda *_: Grade(1, "low", [], "fix", "openai", "m1", 10)
    second = lambda *_: Grade(9, "high", [], "fix", "anthropic", "m2", 10)

    out_none = grade_panel(c, {}, [first, second], reconciler=None, threshold=0.2)
    assert out_none["status"] == "unresolved_disagreement"
    assert out_none["score"] is None

    def broken_reconciler(*_):
        raise RuntimeError("reconciliation outage")

    out_err = grade_panel(c, {}, [first, second], reconciler=broken_reconciler, threshold=0.2)
    assert out_err["status"] == "unresolved_disagreement"
    assert "reconciliation outage" in out_err["error"]


def test_extract_json_handles_markdown_fences_and_rejects_garbage() -> None:
    fenced = '```json\n{"score": 5, "rationale": "ok", "evidence": [], "remediation": "n/a"}\n```'
    parsed = _extract_json_object(fenced)
    assert parsed["score"] == 5

    with pytest.raises(ProviderError, match="JSON schema validation"):
        _extract_json_object("not valid json")
    with pytest.raises(ProviderError, match="expected JSON object"):
        _extract_json_object("[1, 2, 3]")


def test_validate_grade_quarantines_bad_outputs() -> None:
    c = {"id": "x", "name": "X", "weight": 20, "max_score": 10}
    bad_payloads = [
        {"score": 11, "rationale": "x", "evidence": [], "remediation": "x"},
        {"score": -1, "rationale": "x", "evidence": [], "remediation": "x"},
        {"score": True, "rationale": "x", "evidence": [], "remediation": "x"},
        {"score": float("nan"), "rationale": "x", "evidence": [], "remediation": "x"},
        {"score": float("inf"), "rationale": "x", "evidence": [], "remediation": "x"},
        {"score": 5, "rationale": 123, "evidence": [], "remediation": "x"},
        {"score": 5, "rationale": "x", "evidence": "not-a-list", "remediation": "x"},
        "not-a-dict",
    ]
    for payload in bad_payloads:
        with pytest.raises(ProviderError, match="quarantined"):
            validate_grade(payload, c, "test", "mock", 2)


def test_providers_fail_fast_without_api_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    with pytest.raises(ProviderError, match="OPENAI_API_KEY"):
        grade_openai(c, {})
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        grade_anthropic(c, {})


# ---------------------------------------------------------------------------
# Task 4 — Report & Measurements
# ---------------------------------------------------------------------------

def test_rubric_grade_validation_and_weighted_report(tmp_path: Path) -> None:
    c = {"id": "x", "name": "Criterion X", "weight": 20, "max_score": 10}
    result, md = build_report(
        "r1",
        {"version": "1.0", "criteria": [c]},
        {"status": "completed", "duration_seconds": 1.25},
        [
            {
                "criterion": c,
                "status": "graded",
                "score": 5,
                "evidence": ["stdout"],
                "rationale": "partial",
                "remediation": "add test",
                "hops_used": 2,
                "estimated_tokens": 120,
                "estimated_cost_usd": 0.00012,
                "grades": [{"provider": "openai", "model": "m", "score": 5, "latency_ms": 150}],
            }
        ],
        "trace.jsonl",
        "now",
    )
    assert result["status"] == "completed"
    assert result["total_score"] == 10 and result["max_total"] == 20
    assert result["metrics"]["completion_rate_pct"] == 100.0
    assert result["metrics"]["avg_provider_latency_ms"] == 150.0
    assert "add test" in md and "## Measurements" in md

    json_path, md_path = save_report(result, md, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["total_score"] == 10
    assert "# Assessment report — r1" in md_path.read_text(encoding="utf-8")


def test_report_status_partial_all_failed_and_invalid_rubric() -> None:
    c1 = {"id": "a", "name": "A", "weight": 50, "max_score": 10}
    c2 = {"id": "b", "name": "B", "weight": 50, "max_score": 10}

    partial, _ = build_report(
        "r2",
        {"version": "1.0", "criteria": [c1, c2]},
        {"status": "completed"},
        [
            {"criterion": c1, "status": "graded", "score": 10},
            {"criterion": c2, "status": "unavailable", "score": None, "error": "no key"},
        ],
        "t.jsonl",
        "now",
    )
    assert partial["status"] == "completed_partial"
    assert partial["metrics"]["completion_rate_pct"] == 50.0

    failed, _ = build_report(
        "r3",
        {"version": "1.0", "criteria": [c1]},
        {"status": "sandbox_unavailable"},
        [{"criterion": c1, "status": "unavailable", "score": None}],
        "t.jsonl",
        "now",
    )
    assert failed["status"] == "completed_with_grading_errors"
    assert failed["total_score"] == 0

    with pytest.raises(ValueError, match="non-empty"):
        build_report("r4", {"version": "1.0", "criteria": []}, {}, [], "t.jsonl", "now")
    with pytest.raises(ValueError, match="max_score"):
        build_report(
            "r5",
            {"version": "1.0", "criteria": [{"id": "z", "weight": 10, "max_score": 0}]},
            {},
            [],
            "t.jsonl",
            "now",
        )


# ---------------------------------------------------------------------------
# Task 5 — Guardrails (Budget, Step Cap, Retry, Timeout, Quarantine, Secrets)
# ---------------------------------------------------------------------------

def test_budget_rejection_emits_trace() -> None:
    c = {"id": "x", "name": "X", "weight": 1, "max_score": 1}
    events: list[dict] = []
    out = grade_panel(
        c,
        {"blob": "z" * (TOKEN_BUDGET * 4 + 10)},
        [],
        trace=lambda kind, **f: events.append({"type": kind, **f}),
    )
    assert out["status"] == "budget_rejected"
    assert any(e["type"] == "budget_rejection" for e in events)
    assert estimate_tokens("abcd") == 1


def test_panel_honors_hard_hop_cap_and_traces() -> None:
    c = {"id": "x", "name": "X", "weight": 1, "max_score": 1}
    calls: list[int] = []
    events: list[str] = []

    def grader(*_):
        calls.append(1)
        return Grade(1, "ok", [], "", "openai", "model", 1)

    result = grade_panel(
        c,
        {},
        [grader, grader],
        max_hops=1,
        trace=lambda kind, **_: events.append(kind),
    )
    assert len(calls) == 1 and result["hops_used"] == 1
    assert "step_cap_reached" in events


def test_panel_retries_transient_error_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.grading.time.sleep", lambda _: None)
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    attempts = {"n": 0}
    events: list[str] = []

    def flaky_grader(*_):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("transient 503 error")
        return Grade(7, "recovered", ["stdout"], "none", "openai", "m", 25)

    out = grade_panel(c, {}, [flaky_grader], trace=lambda kind, **_: events.append(kind))
    assert out["status"] == "graded" and out["score"] == 7.0
    assert attempts["n"] == 2
    assert "provider_retry" in events and "provider_retry_succeeded" in events


def test_panel_exhausts_retries_and_logs_timeout_and_auth_fast_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.grading.time.sleep", lambda _: None)
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    events: list[str] = []

    def timeout_grader(*_):
        raise RuntimeError("request timeout after 25s")

    out = grade_panel(c, {}, [timeout_grader], trace=lambda kind, **_: events.append(kind))
    assert out["status"] == "unavailable"
    assert events.count("provider_timeout") == 3
    assert "provider_retry_exhausted" in events

    auth_calls = {"n": 0}

    def auth_fail_grader(*_):
        auth_calls["n"] += 1
        raise RuntimeError("HTTP 401 unauthorized")

    grade_panel(c, {}, [auth_fail_grader])
    assert auth_calls["n"] == 1


def test_panel_quarantines_invalid_output_and_traces() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    events: list[str] = []

    def bad_grader(*_):
        return validate_grade({"score": 999}, c, "openai", "m", 5)

    out = grade_panel(c, {}, [bad_grader], trace=lambda kind, **_: events.append(kind))
    assert out["status"] == "unavailable"
    assert "quarantined_invalid_output" in events


def test_secret_hygiene_no_hardcoded_keys_in_repo() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    patterns = [
        re.compile(r"sk-[A-Za-z0-9]{20,}"),
        re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
        re.compile(r"AKIA[0-9A-Z]{16}"),
        re.compile(r"ghp_[A-Za-z0-9]{30,}"),
    ]
    scan_dirs = [
        repo_root / "backend" / "app",
        repo_root / "frontend" / "src",
        repo_root / "examples",
        repo_root / "traces",
    ]
    offenders: list[str] = []
    for directory in scan_dirs:
        if not directory.exists():
            continue
        for file_path in directory.rglob("*"):
            if not file_path.is_file() or "__pycache__" in file_path.parts:
                continue
            text = file_path.read_text(encoding="utf-8", errors="ignore")
            for pat in patterns:
                if pat.search(text):
                    offenders.append(f"{file_path}: matched {pat.pattern}")
    assert not offenders, f"Potential secrets found: {offenders}"


# ---------------------------------------------------------------------------
# API, Worker & CLI Integration Tests
# ---------------------------------------------------------------------------

def test_api_endpoints_and_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)

    assert client.get("/api/health").json()["status"] == "ok"
    rubric = client.get("/api/rubrics").json()
    assert sum(c["weight"] for c in rubric["criteria"]) == 100

    # Validation failures on upload
    assert (
        client.post(
            "/api/assessments",
            data={"name": "   "},
            files={"file": ("a.zip", _zip_bytes({"agent.py": "print(1)"}), "application/zip")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/assessments",
            data={"name": "bad ext"},
            files={"file": ("agent.py", b"print(1)", "text/plain")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/assessments",
            data={"name": "traversal"},
            files={"file": ("bad.zip", _zip_bytes({"../evil.py": "x"}), "application/zip")},
        ).status_code
        == 400
    )

    # Valid upload -> create run (mock background Popen) -> execute worker inline
    created = client.post(
        "/api/assessments",
        data={"name": "API Smoke"},
        files={"file": ("ok.zip", _zip_bytes({"agent.py": 'print("ok")'}), "application/zip")},
    )
    assert created.status_code == 200
    assessment_id = created.json()["id"]

    with patch("app.main.subprocess.Popen") as popen_mock:
        queued = client.post(f"/api/assessments/{assessment_id}/runs?timeout=15")
    assert queued.status_code == 200
    assert popen_mock.called
    run_id = queued.json()["id"]

    # Before worker completes, report returns 409
    assert client.get(f"/api/runs/{run_id}/report/json").status_code == 409
    assert client.get("/api/runs/does-not-exist").status_code == 404
    assert client.get("/api/runs/does-not-exist/trace").status_code == 404

    # Run worker deterministically with mocked sandbox + provider
    monkeypatch.setattr(
        "app.worker.run_candidate",
        lambda *a, **k: {"status": "completed", "exit_code": 0, "stdout": "ok", "duration_seconds": 0.1},
    )
    monkeypatch.setattr(
        "app.worker.grade_openai",
        lambda c, ev: Grade(c["max_score"], "pass", ["stdout"], "none", "openai", "mock", 12),
    )
    monkeypatch.setattr(
        "app.worker.grade_anthropic",
        lambda c, ev: Grade(c["max_score"], "pass", ["stdout"], "none", "anthropic", "mock", 15),
    )
    run_worker(run_id)

    finished = client.get(f"/api/runs/{run_id}").json()
    assert finished["status"] == "completed"
    assert finished["result"]["total_score"] == 100
    assert len(client.get(f"/api/runs/{run_id}/trace").json()) >= 5
    assert client.get(f"/api/runs/{run_id}/report/json").status_code == 200
    assert client.get(f"/api/runs/{run_id}/report/markdown").status_code == 200
    assert client.get(f"/api/runs/{run_id}/report/pdf").status_code == 404

    # Clean up test DB rows
    with SessionLocal() as db:
        db.query(TraceEvent).filter(TraceEvent.run_id == run_id).delete()
        db.query(Run).filter(Run.id == run_id).delete()
        db.query(Assessment).filter(Assessment.id == assessment_id).delete()
        db.commit()


def test_cli_commands_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sample_dir = Path(__file__).resolve().parents[2] / "examples" / "safe_submission"

    assert cli.main(["rubric"]) == 0
    assert '"criteria"' in capsys.readouterr().out

    assert cli.main(["ingest", str(sample_dir), "--no-sandbox"]) == 0
    ingest_out = json.loads(capsys.readouterr().out)
    assert ingest_out["entry_point"] == ["python", "agent.py"]

    ev_file = tmp_path / "evidence.json"
    ev_file.write_text(json.dumps({"stdout": "ready"}), encoding="utf-8")
    assert cli.main(["panel", "--criterion", "multi_model", "--evidence", str(ev_file)]) == 0
    panel_out = json.loads(capsys.readouterr().out)
    assert panel_out["criterion"]["id"] == "multi_model"
    assert "result" in panel_out

    with pytest.raises(SystemExit, match="Unknown criterion"):
        cli.main(["panel", "--criterion", "invalid_id", "--evidence", str(ev_file)])

    out_dir = tmp_path / "cli_out"
    assert cli.main(["assess", str(sample_dir), "--output-dir", str(out_dir), "--no-sandbox"]) == 0
    assess_out = json.loads(capsys.readouterr().out)
    assert Path(assess_out["report_json"]).exists()
    assert Path(assess_out["report_markdown"]).exists()
    assert Path(assess_out["trace_file"]).exists()

    trace_dir = tmp_path / "traces_out"
    assert cli.main(["generate-traces", "--output-dir", str(trace_dir)]) == 0
    trace_out = json.loads(capsys.readouterr().out)
    assert len(trace_out["generated_traces"]) == 5


# ---------------------------------------------------------------------------
# Topic 16 — Open-Source Model Implementation (Ollama / vLLM / Compatible)
# ---------------------------------------------------------------------------

def test_opensource_provider_fails_fast_without_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENSOURCE_BASE_URL", raising=False)
    c = {"id": "x", "name": "X", "weight": 20, "max_score": 20}
    with pytest.raises(ProviderError, match="OPENSOURCE_BASE_URL"):
        grade_opensource(c, {"stdout": "ok"})
    with pytest.raises(ProviderError, match="OPENSOURCE_BASE_URL"):
        reconcile_opensource(c, {"stdout": "ok"}, [])


def test_opensource_provider_parses_fenced_json_and_zero_api_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENSOURCE_BASE_URL", "http://localhost:11434/v1/")
    monkeypatch.setenv("OPENSOURCE_MODEL", "llama3.1:8b")
    monkeypatch.setenv("OPENSOURCE_API_KEY", "local-token")
    captured: dict = {}

    class FakeResp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                '```json\n{"score": 16, "rationale": "solid", '
                                '"evidence": ["stdout"], "remediation": "add docs"}\n```'
                            )
                        }
                    }
                ]
            }

    class FakeClient:
        def __init__(self, timeout: float):
            captured["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url: str, headers: dict, json: dict):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return FakeResp()

    c = {"id": "x", "name": "X", "weight": 20, "max_score": 20}
    with patch("httpx.Client", FakeClient):
        grade = grade_opensource(c, {"stdout": "ready"})
    assert grade.provider == "opensource"
    assert grade.model == "llama3.1:8b"
    assert grade.score == 16.0
    assert captured["url"] == "http://localhost:11434/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer local-token"
    assert captured["timeout"] == 25.0

    # Confirm $0 API token cost in panel calculation for self-hosted open-source weights.
    out = grade_panel(c, {"stdout": "ready"}, [lambda *_: grade])
    assert out["status"] == "graded"
    assert out["estimated_cost_usd"] == 0.0


def test_opensource_provider_quarantines_invalid_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENSOURCE_BASE_URL", "http://localhost:11434/v1")

    class BadResp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"choices": [{"message": {"content": '{"score": 999}'}}]}

    class FakeClient:
        def __init__(self, timeout: float):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return BadResp()

    c = {"id": "x", "name": "X", "weight": 20, "max_score": 20}
    with patch("httpx.Client", FakeClient):
        with pytest.raises(ProviderError, match="quarantined"):
            grade_opensource(c, {"stdout": "ready"})


def test_opensource_reconciler_and_three_vendor_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENSOURCE_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("OPENSOURCE_MODEL", "qwen2.5-coder:7b")

    class RecResp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "score": 14,
                                    "rationale": "balanced across 3 vendors",
                                    "evidence": ["agent.py"],
                                    "remediation": "expand tests",
                                }
                            )
                        }
                    }
                ]
            }

    class FakeClient:
        def __init__(self, timeout: float):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return RecResp()

    c = {"id": "multi", "name": "Panel", "weight": 20, "max_score": 20}
    g_openai = lambda *_: Grade(16, "good", ["stdout"], "n/a", "openai", "gpt-4o-mini", 40)
    g_anth = lambda *_: Grade(15, "good", ["agent.py"], "n/a", "anthropic", "claude-3-5-haiku-latest", 50)
    g_oss = lambda *_: Grade(17, "strong", ["tests"], "n/a", "opensource", "qwen2.5-coder:7b", 60)

    # All 3 agree (spread = 2/20 = 10% <= 20%) -> mean score = 16.0
    agreed = grade_panel(c, {"stdout": "ok"}, [g_openai, g_anth, g_oss], threshold=0.2)
    assert agreed["status"] == "graded"
    assert agreed["score"] == 16.0
    assert len(agreed["grades"]) == 3

    # Outlier triggers open-source reconciler
    g_low = lambda *_: Grade(2, "low", [], "fix", "openai", "gpt-4o-mini", 40)
    with patch("httpx.Client", FakeClient):
        reconciled = grade_panel(
            c,
            {"stdout": "ok"},
            [g_low, g_anth, g_oss],
            reconciler=reconcile_opensource,
            threshold=0.2,
        )
    assert reconciled["reconciled"] is True
    assert reconciled["score"] == 14.0
    assert reconciled["estimated_cost_usd"] > 0.0  # OpenAI + Anthropic non-zero; OSS + OSS-rec = $0


def test_get_configured_graders_and_reconciler_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENSOURCE_BASE_URL", raising=False)
    assert get_configured_graders() == [grade_openai, grade_anthropic]
    assert get_configured_reconciler() is reconcile_openai

    monkeypatch.setenv("OPENSOURCE_BASE_URL", "http://localhost:11434/v1")
    assert get_configured_graders() == [grade_opensource]
    assert get_configured_reconciler() is reconcile_opensource

    monkeypatch.setenv("OPENAI_API_KEY", "dummy-env-value-not-a-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-env-value-not-a-secret")
    assert get_configured_graders() == [grade_openai, grade_anthropic, grade_opensource]
    assert get_configured_reconciler() is reconcile_openai
