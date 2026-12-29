import asyncio
import time
import uuid
from dataclasses import dataclass
from typing import Dict, List, Optional

import httpx

from . import config
from .csv_utils import ParsedRow

CREATED = "created"
ACTIVATED = "created_and_activated"
FAILED = "failed"
PENDING = "pending"


class UpstreamError(Exception):
    pass


@dataclass
class RowResult:
    row: int
    name: str
    address: str
    phone: Optional[str]
    status: str = PENDING
    hospital_id: Optional[int] = None
    error: Optional[str] = None

    def public(self) -> dict:
        d = {"row": self.row, "hospital_id": self.hospital_id, "name": self.name, "status": self.status}
        if self.error:
            d["error"] = self.error
        return d


@dataclass
class BatchJob:
    batch_id: str
    rows: List[RowResult]
    status: str = "pending"  # pending | running | completed | failed
    batch_activated: bool = False
    elapsed: float = 0.0
    error: Optional[str] = None

    @property
    def done_count(self) -> int:
        return sum(r.status in (CREATED, ACTIVATED) for r in self.rows)

    @property
    def failed_count(self) -> int:
        return sum(r.status == FAILED for r in self.rows)

    def progress(self) -> dict:
        total = len(self.rows)
        finished = self.done_count + self.failed_count
        return {"status": self.status, "finished": finished, "total": total,
                "percent": round(100 * finished / total, 1) if total else 100.0}

    def result(self) -> dict:
        return {
            "batch_id": self.batch_id,
            "total_hospitals": len(self.rows),
            "processed_hospitals": self.done_count,
            "failed_hospitals": self.failed_count,
            "processing_time_seconds": round(self.elapsed, 3),
            "batch_activated": self.batch_activated,
            "status": self.status,
            "hospitals": [r.public() for r in self.rows],
        }


class BulkService:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.jobs: Dict[str, BatchJob] = {}

    def create_job(self, rows: List[ParsedRow]) -> BatchJob:
        job = BatchJob(str(uuid.uuid4()), [RowResult(r.row, r.name, r.address, r.phone) for r in rows])
        self.jobs[job.batch_id] = job
        return job

    async def run(self, job: BatchJob) -> BatchJob:
        """Create all pending rows concurrently, then activate if everything succeeded.
        Idempotent: rows already created are skipped, so this doubles as 'resume'."""
        if job.status == "running":
            return job
        job.status, job.error = "running", None
        t0 = time.perf_counter()
        try:
            sem = asyncio.Semaphore(config.CONCURRENCY)
            pending = [r for r in job.rows if r.status in (PENDING, FAILED)]
            await asyncio.gather(*(self._create_row(job, r, sem) for r in pending))
            if job.failed_count == 0 and not job.batch_activated:
                await self._activate(job)
            job.status = "completed" if job.batch_activated else "failed"
        except Exception as exc:  # activation failure etc.
            job.status, job.error = "failed", str(exc)
        finally:
            job.elapsed += time.perf_counter() - t0
        return job

    async def delete_batch(self, job: BatchJob) -> None:
        r = await self._request("DELETE", f"/hospitals/batch/{job.batch_id}")
        if r.status_code >= 400:
            raise UpstreamError(f"HTTP {r.status_code}: {r.text[:200]}")
        self.jobs.pop(job.batch_id, None)

    async def _create_row(self, job: BatchJob, row: RowResult, sem: asyncio.Semaphore) -> None:
        payload = {"name": row.name, "address": row.address, "creation_batch_id": job.batch_id}
        if row.phone:
            payload["phone"] = row.phone
        async with sem:
            try:
                r = await self._request("POST", "/hospitals/", json=payload)
            except UpstreamError as exc:
                row.status, row.error = FAILED, str(exc)
                return
        if r.status_code in (200, 201):
            row.status, row.hospital_id, row.error = CREATED, r.json().get("id"), None
        else:
            row.status, row.error = FAILED, f"HTTP {r.status_code}: {r.text[:200]}"

    async def _activate(self, job: BatchJob) -> None:
        r = await self._request("PATCH", f"/hospitals/batch/{job.batch_id}/activate")
        if r.status_code >= 400:
            raise UpstreamError(f"Activation failed: HTTP {r.status_code}: {r.text[:200]}")
        job.batch_activated = True
        for row in job.rows:
            row.status = ACTIVATED

    async def _request(self, method: str, url: str, **kw) -> httpx.Response:
        """Retry transport errors, 429 and 5xx with exponential backoff; return other responses as-is."""
        last = "unknown error"
        for attempt in range(config.MAX_RETRIES + 1):
            try:
                start = time.perf_counter()
                r = await self.client.request(method, url, **kw)
                end = time.perf_counter() - start
                print(f'Upstream api call: url: {url}, status: {r.status_code}, elapsed: {end}')
                if r.status_code < 500 and r.status_code != 429:
                    return r
                last = f"HTTP {r.status_code}"
            except httpx.TransportError as exc:
                last = f"{type(exc).__name__}: {exc}"
            if attempt < config.MAX_RETRIES:
                await asyncio.sleep(config.RETRY_BACKOFF * 2 ** attempt)
        raise UpstreamError(f"{last} after {config.MAX_RETRIES + 1} attempts")
