"""FastAPI application and CLI bridge for Escalation Preflight.

Routes:
- POST /api/check        : multipart or JSON (ticket_text, har_file/har_json) -> PreflightResult + metrics
- POST /api/batch        : starts or runs a batch over a fixtures folder
- GET  /api/batch/{id}   : returns progress and metrics for a batch job
- GET  /api/ledger       : returns cumulative spend, remaining budget, and calls today
- POST /api/ledger/export: exports full JSONL trace + spend bundle
- GET  /api/fixtures     : returns the 15 eval scenarios for instant inspection
- GET  /                 : serves static/index.html
"""
from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from app.agent import PreflightAgent
from app.batch import run_batch
from app.config import get_settings
from app.ledger import SpendLedger
from eval.score import run_evaluation
from fixtures.generate import EVAL_SCENARIOS, generate_eval_set, generate_scale_set

_BATCH_JOBS: dict[str, dict[str, Any]] = {}


def _load_all_fixtures() -> list[dict[str, Any]]:
    """Return real Playwright recordings from fixtures/real/T01..T10 followed by the 15 template eval scenarios."""
    items: list[dict[str, Any]] = []
    real_root = Path("fixtures/real")
    if real_root.exists():
        for t_dir in sorted([p for p in real_root.iterdir() if p.is_dir() and (p / "ticket.txt").exists()]):
            try:
                ticket_txt = (t_dir / "ticket.txt").read_text(encoding="utf-8")
                har_obj = (
                    json.loads((t_dir / "session.har").read_text(encoding="utf-8"))
                    if (t_dir / "session.har").exists()
                    else {}
                )
                labels_obj = (
                    json.loads((t_dir / "labels.json").read_text(encoding="utf-8"))
                    if (t_dir / "labels.json").exists()
                    else {}
                )
                console_list = (
                    json.loads((t_dir / "console.json").read_text(encoding="utf-8"))
                    if (t_dir / "console.json").exists()
                    else []
                )
                note = str(labels_obj.get("notes") or labels_obj.get("expected_verdict") or "Real Recording")
                items.append({
                    "id": t_dir.name,
                    "title": f"[Real Recording] {note[:72]}",
                    "ticket": ticket_txt,
                    "har": har_obj,
                    "console": console_list if isinstance(console_list, list) else [],
                    "labels": labels_obj,
                })
            except Exception:
                continue
    items.extend(EVAL_SCENARIOS)
    return items


def _resolve_sidecar_console(ticket_id: str, explicit_console: Any = None) -> list[dict[str, Any]] | None:
    if isinstance(explicit_console, list):
        return explicit_console
    if isinstance(explicit_console, str) and explicit_console.strip():
        try:
            parsed = json.loads(explicit_console)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
    for base in (Path("fixtures/real"), Path("fixtures/eval")):
        candidate = base / ticket_id / "console.json"
        if candidate.exists():
            try:
                loaded = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    return loaded
                if isinstance(loaded, dict) and isinstance(loaded.get("messages"), list):
                    return loaded["messages"]
            except Exception:
                pass
    return None


try:
    from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

    app = FastAPI(
        title="Escalation Preflight",
        description="Muse Ember tool-calling preflight agent for support ticket verification against browser HAR logs.",
        version="1.0.0",
    )

    @app.get("/", response_class=HTMLResponse)
    async def serve_index() -> HTMLResponse:
        static_html = Path("static/index.html")
        if static_html.exists():
            return HTMLResponse(static_html.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>Escalation Preflight API running</h1>")

    @app.get("/api/ledger")
    async def get_ledger_status() -> dict[str, Any]:
        ledger = SpendLedger()
        return ledger.get_summary()

    @app.post("/api/ledger/export")
    async def export_ledger_trace() -> dict[str, Any]:
        ledger = SpendLedger()
        return ledger.export_bundle()

    @app.get("/api/fixtures")
    async def list_eval_fixtures() -> dict[str, Any]:
        return {"fixtures": _load_all_fixtures()}

    @app.post("/api/check")
    async def check_ticket_endpoint(
        request: Request,
        ticket_text: str | None = Form(default=None),
        har_file: UploadFile | None = File(default=None),
        ticket_id: str | None = Form(default=None),
    ) -> dict[str, Any]:
        content_type = request.headers.get("content-type", "")
        explicit_console: Any = None
        if "application/json" in content_type:
            body = await request.json()
            t_text = str(body.get("ticket_text") or "")
            har_payload = body.get("har_json") or body.get("har_file") or {}
            t_id = str(body.get("ticket_id") or f"ticket-{uuid.uuid4().hex[:8]}")
            explicit_console = body.get("console_json") or body.get("sidecar_console")
        else:
            t_text = ticket_text or ""
            t_id = ticket_id or f"ticket-{uuid.uuid4().hex[:8]}"
            if har_file is not None:
                raw_bytes = await har_file.read()
                har_payload = raw_bytes.decode("utf-8", errors="replace")
            else:
                har_payload = "{}"

        if not t_text.strip():
            raise HTTPException(status_code=400, detail="ticket_text is required")

        agent = PreflightAgent()
        outcome = await agent.check_ticket(
            ticket_text=t_text,
            har_data=har_payload,
            ticket_id=t_id,
            sidecar_console=_resolve_sidecar_console(t_id, explicit_console),
        )
        return outcome.to_dict()

    @app.post("/api/batch")
    async def start_batch_endpoint(
        request: Request,
        background_tasks: BackgroundTasks,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:
            pass
        folder = str(body.get("fixtures_dir") or "fixtures/scale")
        concurrency = int(body.get("concurrency") or 16)
        limit = int(body.get("limit") or 100)
        no_cache = bool(body.get("no_cache", True))
        sync_run = bool(body.get("sync", False))

        if folder == "fixtures/scale" and not Path(folder).exists():
            generate_scale_set(folder, n=max(limit, 100), seed=42)
        elif folder == "fixtures/eval" and not Path(folder).exists():
            generate_eval_set(folder)

        job_id = f"batch-{uuid.uuid4().hex[:8]}"
        _BATCH_JOBS[job_id] = {"id": job_id, "status": "running", "report": None}

        async def _job() -> None:
            rep = await run_batch(
                folder,
                concurrency=concurrency,
                limit=limit,
                use_cache=not no_cache,
            )
            _BATCH_JOBS[job_id] = {"id": job_id, "status": "completed", "report": rep}

        if sync_run:
            await _job()
            return _BATCH_JOBS[job_id]

        background_tasks.add_task(_job)
        return _BATCH_JOBS[job_id]

    @app.get("/api/batch/{job_id}")
    async def get_batch_status(job_id: str) -> dict[str, Any]:
        if job_id not in _BATCH_JOBS:
            raise HTTPException(status_code=404, detail=f"Unknown batch job '{job_id}'")
        return _BATCH_JOBS[job_id]

except ImportError:
    app = None  # type: ignore[assignment]


async def _cli_dispatch() -> None:
    parser = argparse.ArgumentParser(description="Escalation Preflight JSON RPC Bridge")
    parser.add_argument("cmd", choices=["check", "batch", "eval", "ledger", "export", "fixtures"])
    parser.add_argument("--payload", default="{}", help="JSON payload string")
    parser.add_argument("--payload-file", default="", help="Path to JSON payload file")
    args = parser.parse_args()

    if args.payload_file:
        data = json.loads(Path(args.payload_file).read_text(encoding="utf-8"))
    else:
        data = json.loads(args.payload)

    if args.cmd == "ledger":
        print(json.dumps(SpendLedger().get_summary()))
    elif args.cmd == "export":
        print(json.dumps(SpendLedger().export_bundle()))
    elif args.cmd == "fixtures":
        print(json.dumps({"fixtures": _load_all_fixtures()}))
    elif args.cmd == "check":
        agent = PreflightAgent()
        t_id = str(data.get("ticket_id") or "ticket-live")
        outcome = await agent.check_ticket(
            ticket_text=str(data.get("ticket_text") or ""),
            har_data=data.get("har_json") or data.get("har_text") or "{}",
            ticket_id=t_id,
            sidecar_console=_resolve_sidecar_console(
                t_id,
                data.get("console_json") or data.get("sidecar_console"),
            ),
            use_cache=bool(data.get("use_cache", False)),
        )
        print(json.dumps(outcome.to_dict()))
    elif args.cmd == "batch":
        folder = str(data.get("fixtures_dir") or "fixtures/scale")
        limit = int(data.get("limit") or 100)
        concurrency = int(data.get("concurrency") or 16)
        no_cache = bool(data.get("no_cache", True))
        if folder == "fixtures/scale":
            existing = list(Path(folder).glob("ticket-*")) if Path(folder).exists() else []
            if len(existing) < limit:
                generate_scale_set(folder, n=max(limit, 1000), seed=42)
        elif folder == "fixtures/eval":
            generate_eval_set(folder)
        report = await run_batch(
            folder,
            concurrency=concurrency,
            limit=limit,
            use_cache=not no_cache,
        )
        print(json.dumps(report))
    elif args.cmd == "eval":
        summary = await run_evaluation(use_cache=False)
        print(json.dumps(summary))


if __name__ == "__main__":
    asyncio.run(_cli_dispatch())
