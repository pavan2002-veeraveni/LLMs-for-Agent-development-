"""FastAPI service for uploading submissions, launching workers, and fetching reports."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from sqlalchemy import select

from .config import MAX_UPLOAD_BYTES, SUBMISSIONS_DIR
from .db import Base, SessionLocal, engine
from .ingestion import IngestionError, unpack_submission
from .models import Assessment, Run, TraceEvent
from .rubric_engine import RubricError, load_rubric

Base.metadata.create_all(engine)

app = FastAPI(
    title="Assessment Agent",
    version="1.0.0",
    description="Auditable LLM agent assessment platform",
)
_cors_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


def serialize_run(run: Run) -> dict:
    return {
        "id": run.id,
        "assessment_id": run.assessment_id,
        "status": run.status,
        "rubric_version": run.rubric_version,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "error": run.error,
        "result": json.loads(run.result_json) if run.result_json else None,
    }


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "assessment-agent"}


@app.get("/api/rubrics")
def rubrics() -> dict:
    try:
        return load_rubric()
    except RubricError as exc:
        raise HTTPException(500, f"Invalid rubric configuration: {exc}") from exc


@app.post("/api/assessments")
async def create_assessment(name: str = Form(...), file: UploadFile = File(...)) -> dict:
    clean_name = name.strip()
    if not clean_name:
        raise HTTPException(400, "Assessment name must not be empty")
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(400, "Upload a .zip repository archive")
    body = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Upload exceeds size limit")

    assessment_id = str(uuid.uuid4())
    archive = SUBMISSIONS_DIR / f"{assessment_id}.zip"
    root = SUBMISSIONS_DIR / assessment_id
    archive.write_bytes(body)
    try:
        unpack_submission(archive, root)
    except (zipfile.BadZipFile, IngestionError, OSError, RuntimeError) as exc:
        shutil.rmtree(root, ignore_errors=True)
        raise HTTPException(400, f"Invalid submission archive: {exc}") from exc
    finally:
        archive.unlink(missing_ok=True)

    with SessionLocal() as db:
        item = Assessment(id=assessment_id, name=clean_name[:200], submission_path=str(root))
        db.add(item)
        db.commit()
    return {"id": assessment_id, "name": clean_name[:200], "status": "ready"}


@app.post("/api/assessments/{assessment_id}/runs")
def create_run(assessment_id: str, timeout: int = 60) -> dict:
    with SessionLocal() as db:
        assessment = db.get(Assessment, assessment_id)
        if not assessment:
            raise HTTPException(404, "Assessment not found")
        run = Run(
            id=str(uuid.uuid4()),
            assessment_id=assessment_id,
            status="queued",
            config_json=json.dumps({"timeout": max(5, min(180, timeout))}),
        )
        db.add(run)
        db.commit()
        payload = serialize_run(run)

    if os.getenv("VERCEL"):
        # Serverless functions freeze background subprocesses after returning,
        # so execute the worker inline and return the persisted run state.
        from .worker import run_worker

        run_worker(payload["id"])
        with SessionLocal() as db:
            finished = db.get(Run, payload["id"])
            if finished:
                return serialize_run(finished)
        return payload

    subprocess.Popen(
        [sys.executable, "-m", "app.worker", payload["id"]],
        cwd=str(Path(__file__).resolve().parents[1]),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return payload


@app.get("/api/runs")
def list_runs() -> list[dict]:
    with SessionLocal() as db:
        rows = db.scalars(select(Run).order_by(Run.created_at.desc()).limit(50)).all()
        return [serialize_run(r) for r in rows]


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run:
            raise HTTPException(404, "Run not found")
        return serialize_run(run)


@app.get("/api/runs/{run_id}/trace")
def get_trace(run_id: str) -> list[dict]:
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run:
            raise HTTPException(404, "Run not found")
        events = db.scalars(
            select(TraceEvent)
            .where(TraceEvent.run_id == run_id)
            .order_by(TraceEvent.sequence)
        ).all()
        return [json.loads(x.event_json) for x in events]


@app.get("/api/runs/{run_id}/report/{fmt}")
def get_report(run_id: str, fmt: str) -> Response:
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run:
            raise HTTPException(404, "Run not found")
        if not run.result_json:
            raise HTTPException(409, "Report is not ready")
        if fmt == "json":
            body = json.dumps(json.loads(run.result_json), indent=2)
            media = "application/json"
            ext = "json"
        elif fmt == "markdown":
            body = run.report_markdown or ""
            media = "text/markdown"
            ext = "md"
        else:
            raise HTTPException(404, "Format must be json or markdown")
    return Response(
        body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="assessment-{run_id}.{ext}"'},
    )
