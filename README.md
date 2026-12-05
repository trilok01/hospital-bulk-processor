# Hospital Bulk Processing API

A FastAPI service that accepts a CSV of hospitals and loads it into the
[Hospital Directory API](https://hospital-directory.onrender.com/docs) as a single batch.
Every row is created under a shared `creation_batch_id` (so rows stay **inactive**), and the batch
is **activated only if every row succeeded**.

**Live demo:** https://hospital-bulk-processor-j9a3.onrender.com/docs

> Hosted on Render's free tier, so the first request after a period of inactivity can take
> 30-60 seconds while the service wakes up. The upstream Hospital Directory API has the same behaviour.

## Quick start

### Try the live app
```bash
curl -F file=@sample_hospitals.csv https://hospital-bulk-processor-j9a3.onrender.com/hospitals/bulk
```
Or open the [Swagger UI](https://hospital-bulk-processor-j9a3.onrender.com/docs) and use "Try it out".

### Run locally
```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload                         # http://localhost:8000/docs
```

### Run with Docker
```bash
docker compose up --build                             # http://localhost:8000/docs
```

### Run the tests
```bash
pip install -r requirements-dev.txt
python -m pytest
```

## CSV format

```csv
name,address,phone
General Hospital,123 Main St,555-1234
City Care,45 Oak Avenue,
```

- `name` and `address` are required; `phone` is optional.
- Maximum 20 hospitals per file.
- UTF-8 (a BOM from Excel is handled); header names are case-insensitive.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness check |
| POST | `/hospitals/bulk` | Upload a CSV and process it. Waits and returns the full result. Add `?async_mode=true` to get `202` + `batch_id` immediately |
| GET | `/hospitals/bulk/{batch_id}` | Poll status, progress percentage and per-row results |
| POST | `/hospitals/bulk/{batch_id}/resume` | Retry only the failed rows of a batch, then activate |
| POST | `/hospitals/bulk/validate` | Validate a CSV without calling the upstream API |
| DELETE | `/hospitals/bulk/{batch_id}` | Delete an abandoned batch upstream and locally |

### Example response (`POST /hospitals/bulk`)

```json
{
  "batch_id": "550e8400-e29b-41d4-a716-446655440000",
  "total_hospitals": 3,
  "processed_hospitals": 3,
  "failed_hospitals": 0,
  "processing_time_seconds": 1.42,
  "batch_activated": true,
  "status": "completed",
  "hospitals": [
    { "row": 1, "hospital_id": 101, "name": "General Hospital", "status": "created_and_activated" }
  ]
}
```

Row statuses: `created_and_activated`, `created` (batch not yet activated), `failed` (with an `error` message), `pending`.

### Error responses

| Code | When |
|---|---|
| 400 | Uploaded file is not a `.csv` |
| 422 | CSV validation failed; the body lists **all** problems found |
| 404 | Unknown `batch_id` |
| 409 | Resuming a batch that is running or already activated |
| 502 | Upstream API failed while deleting a batch |

## Processing workflow

1. Validate the CSV (columns, blank values, row limit, encoding).
2. Generate a batch UUID.
3. `POST /hospitals/` for each row with that `creation_batch_id` (rows are created inactive).
4. If **all** rows succeeded, `PATCH /hospitals/batch/{batch_id}/activate`.
5. Return the processing summary.

If any row fails, the batch is **not** activated, so consumers never see a partial import.
Call `/resume` to retry only the failed rows (same batch ID), or `DELETE` to discard the batch.

## Design decisions

- **Concurrency:** rows are created in parallel with `asyncio.gather`, capped by a semaphore
  (`CONCURRENCY`, default 5) over one pooled `httpx.AsyncClient`. This avoids 20 sequential round trips
  while not overwhelming the upstream service.
- **All-or-nothing activation:** the batch is activated only when zero rows failed. This is covered by
  `test_partial_failure_blocks_activation_then_resume`.
- **Resilience:** timeouts, connection errors, `429` and `5xx` responses are retried with exponential
  backoff (handles Render cold starts). Other `4xx` responses are not retried and are reported per row.
- **Idempotent resume:** rows already created are never posted again, so resuming cannot create duplicates.
- **Validation:** all CSV errors are reported together rather than one at a time.
- **Layering:** `csv_utils.py` (pure parsing) -> `service.py` (orchestration and upstream calls) ->
  `main.py` (HTTP layer). Each layer is testable on its own.

## Project structure

```
app/
  config.py      environment-based settings
  csv_utils.py   CSV parsing and validation
  service.py     bulk orchestration, retries, activation, job state
  main.py        FastAPI endpoints
tests/
  test_csv_utils.py   unit tests for parsing/validation
  test_bulk.py        integration tests against a mocked upstream API
Dockerfile, docker-compose.yml, sample_hospitals.csv
```

## Configuration

Environment variables (all optional):

| Variable | Default | Meaning |
|---|---|---|
| `HOSPITAL_API_BASE_URL` | `https://hospital-directory.onrender.com` | Upstream API root |
| `CONCURRENCY` | `5` | Parallel upstream calls |
| `REQUEST_TIMEOUT` | `30` | Seconds per upstream request |
| `MAX_RETRIES` | `3` | Retries after the first failed attempt |
| `RETRY_BACKOFF` | `0.5` | Base seconds for exponential backoff |
| `MAX_CSV_ROWS` | `20` | Maximum rows per upload |
| `MAX_FILE_BYTES` | `262144` | Maximum upload size |

## Testing

`python -m pytest` runs 16 tests covering:

- CSV validation (missing columns, blank fields, row limit, empty file)
- The happy path, including the optional phone field
- Partial failure, where activation is blocked and then `/resume` retries only failed rows
- Retries on transient `503` responses
- Async mode, the polling endpoint, `404` handling and batch deletion

The upstream Hospital Directory API is replaced by an in-process fake (`httpx.MockTransport`),
so tests are fast and need no network.

## Limitations and next steps

- **In-memory storage:** batch state is lost on restart (allowed by the brief). To scale horizontally,
  move job state to Redis and the background work to a queue (Celery/RQ).
- **Progress:** polling only; a WebSocket stream would be a straightforward addition.
- **Rate limits:** concurrency is fixed per process; a shared limiter would be needed across multiple instances.

## Deployment (Render)

New Web Service from this repository, runtime **Docker**, health check path `/health`.
The container listens on the `$PORT` that Render provides.
