"""WS-P6: T05 real ingestion path + async background jobs.

Public surface (wired by the lead during integration; parallel workstreams
never edit ``app/api/main.py`` or ``core/orchestration/pipeline.py``):

- ``JobStore`` protocol + ``InMemoryJobStore`` / ``JsonFileJobStore``
- ``JobQueue`` (Redis rpush/blpop on ``REDIS_URL``, in-process deque fallback)
- ``docling_ingest`` job handler (guarded docling import -> ``blocked``
  ``docling_unavailable_on_worker`` when absent; real ``ingest_reply`` runs
  when a pre-extracted ``text_export`` is supplied)
- ``QuoteSink`` protocol + ``InMemoryQuoteSink`` (WS-P3 wires a DB-backed one
  behind the same interface)
- ``build_jobs_router(...)`` — POST /tenders/{id}/replies (202 + job_id) and
  GET /jobs/{job_id}
- ``python -m app.jobs.worker`` entry point
"""

from .handlers import (
    DoclingUnavailableError,
    InMemoryQuoteSink,
    QuoteSink,
    docling_ingest,
)
from .queue import JobQueue, build_queue
from .router import build_jobs_router
from .store import (
    InMemoryJobStore,
    Job,
    JobState,
    JobStore,
    JsonFileJobStore,
)

__all__ = [
    "DoclingUnavailableError",
    "InMemoryJobStore",
    "InMemoryQuoteSink",
    "Job",
    "JobQueue",
    "JobState",
    "JobStore",
    "JsonFileJobStore",
    "QuoteSink",
    "build_jobs_router",
    "build_queue",
    "docling_ingest",
]
