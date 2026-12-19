"""FastAPI web server and REST API for the Crash Report Categoriser."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from io import TextIOWrapper
from pathlib import Path
from threading import Lock
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from ..db import DEFAULT_DB_PATH
from ..service import CategoriserService

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(db_path: str | Path | None = None) -> FastAPI:
    resolved_db = Path(db_path or os.environ.get("CRASH_CAT_DB", str(DEFAULT_DB_PATH)))
    service = CategoriserService(resolved_db)

    app = FastAPI(
        title="Crash Report Categoriser",
        version="1.0.0",
        description="Incremental crash report grouping, lifecycle tracking, and prioritisation.",
    )
    app.state.service = service
    writer = Lock()

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.post("/api/ingest")
    def api_ingest(file: UploadFile = File(...)) -> dict:
        # FastAPI runs sync endpoints in a worker. Reuse the upload spool directly.
        with writer:
            stream = TextIOWrapper(file.file, encoding="utf-8-sig", errors="replace")
            try:
                batch = service.ingest_stream(file.filename or "upload.txt", stream)
            finally:
                stream.detach()
            issues = service.list_issues(include_traces=False)
            return {"batch": asdict(batch), "issues": [asdict(i) for i in issues]}

    @app.get("/api/issues")
    def api_list_issues(
        status: Optional[str] = Query(default=None, pattern="^(new|ongoing|back|quiet)$"),
    ) -> dict:
        issues = service.list_issues(status_filter=status, include_traces=False)
        batches = service.list_batches()
        return {
            "batches": [asdict(b) for b in batches],
            "latest_batch": asdict(batches[-1]) if batches else None,
            "issues": [asdict(i) for i in issues],
        }

    @app.get("/api/issues/{issue_id}", response_model=None)
    def api_issue_detail(
        issue_id: str,
        limit: int = Query(default=100, ge=1, le=5000),
        offset: int = Query(default=0, ge=0, le=2**63 - 1),
        all_reports: bool = Query(default=False),
    ) -> dict | StreamingResponse:
        effective_limit = 0 if all_reports else limit
        detail = service.get_issue_detail(
            issue_id,
            report_limit=effective_limit,
            report_offset=0 if all_reports else offset,
        )
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Issue {issue_id} not found")
        if all_reports:

            def export():
                meta = {
                    "issue": asdict(detail["issue"]),
                    "aliases": detail["aliases"],
                    "returned_reports": detail["issue"].total_reports,
                }
                yield json.dumps(meta)[:-1] + ', "reports":['
                for index, report in enumerate(service.db.iter_issue_reports(issue_id)):
                    yield ("," if index else "") + json.dumps(report)
                yield "]}"

            return StreamingResponse(export(), media_type="application/json")
        return {
            "issue": asdict(detail["issue"]),
            "aliases": detail["aliases"],
            "reports": detail["reports"],
            "returned_reports": len(detail["reports"]),
        }

    @app.get("/api/batches")
    def api_batches() -> dict:
        return {"batches": [asdict(b) for b in service.list_batches()]}

    @app.post("/api/reset")
    def api_reset() -> dict:
        with writer:
            service.reset()
        return {"status": "reset", "message": "All state cleared."}

    return app


app = create_app()
