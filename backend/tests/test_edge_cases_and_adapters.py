"""Additional unit & integration tests covering SDK adapters, edge cases, worker failures, and CLI panel."""

from __future__ import annotations

import json
import sys
import types
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.db import SessionLocal
from app.grading import (
    Grade,
    grade_anthropic,
    grade_openai,
    grade_panel,
    reconcile_openai,
    validate_grade,
)
from app.ingestion import IngestionError, discover_entry, unpack_submission
from app.main import app
from app.models import Assessment, Run, TraceEvent
from app.rubric_engine import RubricError
from app.sandbox import SandboxUnavailable
from app.worker import run_worker


def _make_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


# ---------------------------------------------------------------------------
# SDK Provider Adapters (OpenAI / Anthropic / Reconciliation) — mocked SDKs
# ---------------------------------------------------------------------------

def test_grade_openai_adapter_passes_timeout_and_validates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured["create_kwargs"] = kwargs
            msg = types.SimpleNamespace(
                content=json.dumps(
                    {
                        "score": 12,
                        "rationale": "Strong sandbox flags",
                        "evidence": ["sandbox.py"],
                        "remediation": "Add fuzz tests",
                    }
                )
            )
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    class FakeOpenAI:
        def __init__(self, **kwargs):
            captured["init_kwargs"] = kwargs
            self.chat = types.SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setenv("OPENAI_API_KEY", "test-placeholder-not-real")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=FakeOpenAI))

    c = {"id": "guardrails", "name": "Guardrails", "weight": 20, "max_score": 20}
    grade = grade_openai(c, {"stdout": "ok"})
    assert grade.provider == "openai"
    assert grade.model == "gpt-4o-mini"
    assert grade.score == 12.0
    assert captured["init_kwargs"]["timeout"] == 25
    assert captured["init_kwargs"]["max_retries"] == 0
    assert captured["create_kwargs"]["response_format"] == {"type": "json_object"}


def test_grade_anthropic_adapter_parses_fenced_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    class FakeMessages:
        def create(self, **kwargs):
            captured["create_kwargs"] = kwargs
            content = (
                "```json\n"
                + json.dumps(
                    {
                        "score": 18,
                        "rationale": "Clean rubric engine",
                        "evidence": ["rubric_engine.py"],
                        "remediation": "None",
                    }
                )
                + "\n```"
            )
            return types.SimpleNamespace(content=[types.SimpleNamespace(text=content)])

    class FakeAnthropic:
        def __init__(self, **kwargs):
            captured["init_kwargs"] = kwargs
            self.messages = FakeMessages()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder-not-real")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=FakeAnthropic))

    c = {"id": "rubric_engine", "name": "Rubric engine", "weight": 20, "max_score": 20}
    grade = grade_anthropic(c, {"stdout": "ok"})
    assert grade.provider == "anthropic"
    assert grade.score == 18.0
    assert captured["init_kwargs"]["timeout"] == 25
    assert captured["init_kwargs"]["max_retries"] == 0


def test_reconcile_openai_adapter_returns_parsed_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeCompletions:
        def create(self, **kwargs):
            msg = types.SimpleNamespace(
                content=json.dumps(
                    {
                        "score": 10,
                        "rationale": "Split difference based on evidence",
                        "evidence": ["stdout"],
                        "remediation": "Expand test coverage",
                    }
                )
            )
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setenv("OPENAI_API_KEY", "test-placeholder-not-real")
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=FakeOpenAI))

    c = {"id": "multi_model", "name": "Multi-model", "weight": 20, "max_score": 20}
    grades = [
        Grade(4.0, "low", ["a"], "fix", "openai", "m1", 10),
        Grade(16.0, "high", ["b"], "none", "anthropic", "m2", 12),
    ]
    out = reconcile_openai(c, {"stdout": "ok"}, grades)
    assert out["score"] == 10


# ---------------------------------------------------------------------------
# Panel & Validation Edge Cases
# ---------------------------------------------------------------------------

def test_panel_threshold_boundary_does_not_reconcile() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    reconciler_called = {"flag": False}

    def reconciler(*_):
        reconciler_called["flag"] = True
        return {"score": 5, "rationale": "r", "evidence": [], "remediation": "r"}

    g1 = lambda *_: Grade(6.0, "ok", ["a"], "none", "openai", "m1", 5)
    g2 = lambda *_: Grade(8.0, "ok", ["b"], "none", "anthropic", "m2", 7)
    out = grade_panel(c, {}, [g1, g2], reconciler=reconciler, threshold=0.20)
    assert out["disagreement_ratio"] == 0.2
    assert out["reconciled"] is False
    assert reconciler_called["flag"] is False
    assert out["score"] == 7.0


def test_panel_single_vendor_survives_when_second_fails() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    g1 = lambda *_: Grade(8.0, "good", ["stdout"], "none", "openai", "m1", 11)

    def broken(*_):
        raise RuntimeError("ANTHROPIC_API_KEY is not configured")

    out = grade_panel(c, {}, [g1, broken])
    assert out["status"] == "graded"
    assert out["score"] == 8.0
    assert len(out["grades"]) == 1
    assert len(out["provider_errors"]) == 1


def test_panel_step_cap_blocks_reconciliation() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    g1 = lambda *_: Grade(1.0, "low", [], "fix", "openai", "m1", 5)
    g2 = lambda *_: Grade(9.0, "high", [], "fix", "anthropic", "m2", 5)
    rec = lambda *_: {"score": 5, "rationale": "r", "evidence": [], "remediation": "r"}
    out = grade_panel(c, {}, [g1, g2], reconciler=rec, threshold=0.2, max_hops=2)
    assert out["status"] == "unresolved_disagreement"
    assert "Step cap reached" in out["error"]
    assert out["hops_used"] == 2


def test_validate_grade_truncates_oversized_fields() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    raw = {
        "score": 5,
        "rationale": "r" * 2000,
        "evidence": ["e" * 500 for _ in range(15)],
        "remediation": "m" * 2000,
    }
    grade = validate_grade(raw, c, "openai", "m1", -5)
    assert len(grade.rationale) == 1200
    assert len(grade.evidence) == 10
    assert all(len(item) == 300 for item in grade.evidence)
    assert len(grade.remediation) == 1000
    assert grade.latency_ms == 0


# ---------------------------------------------------------------------------
# Ingestion Security & Priority Edge Cases
# ---------------------------------------------------------------------------

def test_ingestion_rejects_absolute_and_drive_letter_paths(tmp_path: Path) -> None:
    abs_zip = _make_zip(tmp_path / "abs.zip", {"/etc/passwd": "root"})
    with pytest.raises(IngestionError, match="Unsafe archive path"):
        unpack_submission(abs_zip, tmp_path / "abs_out")

    drive_zip = _make_zip(tmp_path / "drive.zip", {"C:/Windows/win.ini": "x"})
    with pytest.raises(IngestionError, match="Unsafe archive path"):
        unpack_submission(drive_zip, tmp_path / "drive_out")


def test_discover_entry_prefers_agent_py_and_nested_depth(tmp_path: Path) -> None:
    repo = tmp_path / "multi"
    (repo / "src").mkdir(parents=True)
    (repo / "helper.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "main.py").write_text("print('main')\n", encoding="utf-8")
    (repo / "src" / "agent.py").write_text("print('agent')\n", encoding="utf-8")
    assert discover_entry(repo) == ["python", str(Path("src") / "agent.py")]


# ---------------------------------------------------------------------------
# Worker Failure & Graceful Degradation Paths
# ---------------------------------------------------------------------------

def test_worker_ignores_unknown_run_id() -> None:
    assert run_worker(f"nonexistent-{uuid.uuid4().hex}") is None


def test_worker_records_failed_status_on_missing_submission(tmp_path: Path) -> None:
    assessment_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    with SessionLocal() as db:
        db.add(
            Assessment(
                id=assessment_id,
                name="Missing Dir",
                submission_path=str(tmp_path / "missing"),
            )
        )
        db.add(Run(id=run_id, assessment_id=assessment_id, status="queued"))
        db.commit()

    run_worker(run_id)

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        events = db.query(TraceEvent).filter(TraceEvent.run_id == run_id).all()
        assert run is not None and run.status == "failed"
        assert "IngestionError" in (run.error or "")
        assert any(e.event_type == "run_failed" for e in events)
        db.query(TraceEvent).filter(TraceEvent.run_id == run_id).delete()
        db.query(Run).filter(Run.id == run_id).delete()
        db.query(Assessment).filter(Assessment.id == assessment_id).delete()
        db.commit()


def test_worker_degrades_gracefully_when_sandbox_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "agent.py").write_text("print('ok')\n", encoding="utf-8")
    assessment_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    with SessionLocal() as db:
        db.add(Assessment(id=assessment_id, name="No Docker", submission_path=str(repo)))
        db.add(Run(id=run_id, assessment_id=assessment_id, status="queued"))
        db.commit()

    monkeypatch.setattr(
        "app.worker.run_candidate",
        lambda *a, **k: (_ for _ in ()).throw(SandboxUnavailable("Docker offline")),
    )
    monkeypatch.setattr(
        "app.worker.grade_openai",
        lambda c, ev: (_ for _ in ()).throw(RuntimeError("OPENAI_API_KEY is not configured")),
    )
    monkeypatch.setattr(
        "app.worker.grade_anthropic",
        lambda c, ev: (_ for _ in ()).throw(RuntimeError("ANTHROPIC_API_KEY is not configured")),
    )
    run_worker(run_id)

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        events = db.query(TraceEvent).filter(TraceEvent.run_id == run_id).all()
        assert run is not None and run.status == "completed_with_grading_errors"
        result = json.loads(run.result_json or "{}")
        assert result["execution"]["status"] == "sandbox_unavailable"
        assert any(e.event_type == "sandbox_unavailable" for e in events)
        db.query(TraceEvent).filter(TraceEvent.run_id == run_id).delete()
        db.query(Run).filter(Run.id == run_id).delete()
        db.query(Assessment).filter(Assessment.id == assessment_id).delete()
        db.commit()


# ---------------------------------------------------------------------------
# API Edge Cases & CLI `panel` Subcommand
# ---------------------------------------------------------------------------

def test_api_upload_size_limit_unknown_assessment_and_rubric_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)

    monkeypatch.setattr("app.main.MAX_UPLOAD_BYTES", 10)
    resp = client.post(
        "/api/assessments",
        data={"name": "Too Large"},
        files={"file": ("big.zip", b"0123456789abcdef", "application/zip")},
    )
    assert resp.status_code == 413

    assert client.post("/api/assessments/unknown-id/runs").status_code == 404

    with patch("app.main.load_rubric", side_effect=RubricError("corrupt rubric")):
        assert client.get("/api/rubrics").status_code == 500


def test_api_cors_header_and_report_attachment_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)
    resp = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"

    # Verify attachment header on completed run
    assessment_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    with SessionLocal() as db:
        db.add(Assessment(id=assessment_id, name="Headers", submission_path="/tmp/none"))
        db.add(
            Run(
                id=run_id,
                assessment_id=assessment_id,
                status="completed",
                result_json=json.dumps({"total_score": 100, "max_total": 100}),
                report_markdown="# Report",
            )
        )
        db.commit()

    r_json = client.get(f"/api/runs/{run_id}/report/json")
    r_md = client.get(f"/api/runs/{run_id}/report/markdown")
    assert r_json.status_code == 200
    assert f'assessment-{run_id}.json' in r_json.headers["content-disposition"]
    assert r_md.status_code == 200
    assert f'assessment-{run_id}.md' in r_md.headers["content-disposition"]

    with SessionLocal() as db:
        db.query(Run).filter(Run.id == run_id).delete()
        db.query(Assessment).filter(Assessment.id == assessment_id).delete()
        db.commit()


def test_cli_panel_subcommand(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ev_file = tmp_path / "evidence.json"
    ev_file.write_text(json.dumps({"execution": {"status": "completed"}}), encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    assert cli.main(["panel", "--criterion", "multi_model", "--evidence", str(ev_file)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["criterion"]["id"] == "multi_model"
    assert payload["result"]["status"] == "unavailable"
    assert payload["result"]["hops_used"] == 2

    with pytest.raises(SystemExit, match="Unknown criterion"):
        cli.main(["panel", "--criterion", "does_not_exist", "--evidence", str(ev_file)])


def test_opensource_rejects_bad_url_scheme_and_malformed_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.grading import ProviderError, grade_opensource

    c = {"id": "multi_model", "name": "Multi-model", "weight": 20, "max_score": 20}
    monkeypatch.setenv("OPENSOURCE_BASE_URL", "file:///etc/passwd")
    with pytest.raises(ProviderError, match="invalid url or unsupported scheme"):
        grade_opensource(c, {"stdout": "ok"})

    monkeypatch.setenv("OPENSOURCE_BASE_URL", "http://localhost:11434/v1")

    class BadResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"error": "model not loaded"}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return BadResponse()

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(Client=FakeClient))
    with pytest.raises(ProviderError, match="quarantined"):
        grade_opensource(c, {"stdout": "ok"})


def test_panel_custom_reconciler_model_name_preserved() -> None:
    c = {"id": "x", "name": "X", "weight": 10, "max_score": 10}
    g1 = lambda *_: Grade(1.0, "low", [], "fix", "openai", "m1", 5)
    g2 = lambda *_: Grade(9.0, "high", [], "fix", "anthropic", "m2", 5)

    def my_custom_reconciler(*_):
        return {"score": 5.0, "rationale": "balanced", "evidence": [], "remediation": "none"}

    out = grade_panel(c, {}, [g1, g2], reconciler=my_custom_reconciler, threshold=0.2)
    assert out["reconciled"] is True
    assert out["score"] == 5.0
