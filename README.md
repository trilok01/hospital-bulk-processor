# Hospital Bulk Processing API

FastAPI service that accepts a CSV of hospitals and loads it into the
[Hospital Directory API](https://hospital-directory.onrender.com/docs) as one atomic-ish batch:
create every row with a shared `creation_batch_id` (rows stay inactive), then activate the batch only if **all** rows succeeded.

## Run
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload          # http://localhost:8000/docs
# or
docker compose up --build
# tests
pip install -r requirements-dev.txt && pytest
```
Try it: `curl -F file=@sample_hospitals.csv localhost:8000/hospitals/bulk`

## Endpoints
| Method | Path | Purpose |
|---|---|---|
| POST | `/hospitals/bulk` | Upload CSV (`name,address,phone`; max 20 rows). Returns the full result. `?async_mode=true` returns `202` + `batch_id` immediately |
| GET | `/hospitals/bulk/{batch_id}` | Polling: status, progress %, per-row results |
| POST | `/hospitals/bulk/{batch_id}/resume` | Retry only failed rows of the same batch, then activate |
| POST | `/hospitals/bulk/validate` | Validate a CSV without calling the upstream API |
| DELETE | `/hospitals/bulk/{batch_id}` | Delete an abandoned batch upstream |

## Design
- **Concurrency**: rows are created in parallel (`asyncio.gather` + semaphore, `CONCURRENCY=5`) over one pooled `httpx.AsyncClient`, instead of 20 sequential calls (~10x faster than the sample's 250s).
- **Atomic activation**: the batch is activated only when zero rows failed, so consumers never see a partial import. Failed batches stay inactive and can be resumed or deleted.
- **Resilience**: retries with exponential backoff on timeouts/429/5xx (Render free tier cold-starts); 4xx are not retried and are reported per row.
- **Resume is idempotent**: successfully created rows are never re-posted.
- **Validation**: all CSV errors are reported at once (missing columns, blank name/address, >20 rows, encoding, empty file); BOM and header casing handled.
- **Storage**: in-memory job store (allowed by the brief). To scale out, swap `BulkService.jobs` for Redis and the background task for a queue.

## Config (env)
`HOSPITAL_API_BASE_URL`, `CONCURRENCY`, `REQUEST_TIMEOUT`, `MAX_RETRIES`, `RETRY_BACKOFF`, `MAX_CSV_ROWS`.

## Deploy on Render
New Web Service from the repo -> Runtime: Docker (uses `$PORT`). Health check path: `/health`.
