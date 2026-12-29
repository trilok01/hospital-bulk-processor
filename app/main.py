from contextlib import asynccontextmanager

import httpx
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from . import config
from .csv_utils import CSVValidationError, parse_csv
from .service import BulkService, UpstreamError
import time

@asynccontextmanager
async def lifespan(app: FastAPI):
    client = httpx.AsyncClient(base_url=config.HOSPITAL_API_BASE_URL, timeout=config.REQUEST_TIMEOUT)
    app.state.service = BulkService(client)
    yield
    await client.aclose()


app = FastAPI(title="Hospital Bulk Processing API", version="1.0.0", lifespan=lifespan)


async def _read_csv(file: UploadFile):
    if file.filename and not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Upload must be a .csv file")
    try:
        start = time.perf_counter()
        parsed_result = parse_csv(await file.read())
        end = time.perf_counter() - start
        print(f"parsed {len(parsed_result)} rows in {end - start} seconds")
        return parsed_result
    except CSVValidationError as exc:
        raise HTTPException(422, {"message": "CSV validation failed", "errors": exc.errors})


def _job_or_404(request: Request, batch_id: str):
    job = request.app.state.service.jobs.get(batch_id)
    if not job:
        raise HTTPException(404, f"Unknown batch_id {batch_id}")
    return job


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/hospitals/bulk/validate")
async def validate_csv(file: UploadFile = File(...)):
    """Dry-run validation: nothing is sent to the Hospital Directory API."""
    rows = await _read_csv(file)
    return {"valid": True, "total_rows": len(rows)}


@app.post("/hospitals/bulk")
async def bulk_create(request: Request, background: BackgroundTasks, file: UploadFile = File(...),
                      async_mode: bool = False):
    """Process a CSV. By default waits and returns the full result.
        With ?async_mode=true returns 202 + batch_id immediately; poll GET /hospitals/bulk/{batch_id}."""
    rows = await _read_csv(file)
    service: BulkService = request.app.state.service
    job = service.create_job(rows)
    if async_mode:
        background.add_task(service.run, job)
        return JSONResponse(status_code=202, content={"batch_id": job.batch_id, **job.progress()})
    await service.run(job)
    return job.result()


@app.get("/hospitals/bulk/{batch_id}")
async def bulk_status(request: Request, batch_id: str):
    """Polling endpoint: progress + per-row results."""
    job = _job_or_404(request, batch_id)
    return {**job.result(), "progress": job.progress()}


@app.post("/hospitals/bulk/{batch_id}/resume")
async def bulk_resume(request: Request, batch_id: str):
    """Retry only the failed/pending rows of an existing batch (same batch_id), then activate."""
    job = _job_or_404(request, batch_id)
    if job.status == "running":
        raise HTTPException(409, "Batch is currently running")
    if job.batch_activated:
        raise HTTPException(409, "Batch already completed and activated")
    await request.app.state.service.run(job)
    return job.result()


@app.delete("/hospitals/bulk/{batch_id}")
async def bulk_delete(request: Request, batch_id: str):
    """Discard a failed/abandoned batch upstream and locally."""
    job = _job_or_404(request, batch_id)
    try:
        await request.app.state.service.delete_batch(job)
    except UpstreamError as exc:
        raise HTTPException(502, str(exc))
    return {"batch_id": batch_id, "deleted": True}
