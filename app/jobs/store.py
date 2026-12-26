"""Job store: protocol + in-memory and JSON-file implementations.

Job lifecycle states (``JobState``):

- ``queued``   — created, waiting on the queue
- ``running``  — claimed by a worker
- ``succeeded``— finished, result attached
- ``failed``   — raised a handled error, retriable
- ``blocked``  — cannot run on this worker (e.g. docling unavailable)

``progress`` is a float in ``[0, 1]``. ``error`` and ``result`` are optional
strings (the result is a compact JSON summary — the heavy artifacts live in
the persistence layer, WS-P3).

``JsonFileJobStore`` writes one JSON file per job under ``JOB_STORE_PATH``
(default ``./data/jobs`` or the ``JOB_STORE_PATH`` env var), which makes job
state durable across a worker restart — verified by a simulated-restart
test. WS-P3 replaces it with a DB-backed store behind the same protocol.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


class JobState(str):
    """One of the fixed job states. Prevents typos at call sites."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"


class Job:
    """A unit of background work (plain data holder, JSON-serialisable)."""

    __slots__ = (
        "attempts",
        "created_at",
        "error",
        "job_id",
        "kind",
        "payload",
        "progress",
        "result",
        "state",
        "updated_at",
    )

    def __init__(
        self,
        *,
        kind: str,
        payload: dict[str, Any],
        job_id: str | None = None,
        state: str = JobState.QUEUED,
        progress: float = 0.0,
        error: str | None = None,
        result: str | None = None,
        attempts: int = 0,
    ) -> None:
        self.job_id = job_id or f"job_{uuid.uuid4().hex[:12]}"
        self.kind = kind
        self.payload = payload
        self.state = state
        self.progress = progress
        self.error = error
        self.result = result
        self.attempts = attempts
        self.created_at = datetime.now(UTC).isoformat()
        self.updated_at = self.created_at

    def touch(self) -> None:
        self.updated_at = datetime.now(UTC).isoformat()

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "payload": self.payload,
            "state": self.state,
            "progress": self.progress,
            "error": self.error,
            "result": self.result,
            "attempts": self.attempts,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Job:
        job = cls(
            kind=data["kind"],
            payload=data.get("payload", {}),
            job_id=data.get("job_id"),
            state=data.get("state", JobState.QUEUED),
            progress=data.get("progress", 0.0),
            error=data.get("error"),
            result=data.get("result"),
            attempts=data.get("attempts", 0),
        )
        job.created_at = data.get("created_at", job.created_at)
        job.updated_at = data.get("updated_at", job.updated_at)
        return job


@runtime_checkable
class JobStore(Protocol):
    """Persistence protocol for jobs (InMemory / JsonFile / DB in WS-P3)."""

    def create_job(self, job: Job) -> Job: ...
    def update_job(self, job: Job) -> Job: ...
    def get_job(self, job_id: str) -> Job | None: ...
    def list_jobs(self) -> list[Job]: ...


class InMemoryJobStore:
    """Thread-safe in-memory store (tests, single-process dev)."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create_job(self, job: Job) -> Job:
        with self._lock:
            if job.job_id in self._jobs:
                raise ValueError(f"job {job.job_id} already exists")
            self._jobs[job.job_id] = job
        return job

    def update_job(self, job: Job) -> Job:
        job.touch()
        with self._lock:
            self._jobs[job.job_id] = job
        return job

    def get_job(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        return list(self._jobs.values())


class JsonFileJobStore:
    """Durable file-backed store: one JSON file per job.

    Survives a process restart (simulated in tests by re-instantiating the
    store against the same directory). Directory defaults to ``JOB_STORE_PATH``
    env or ``<repo>/data/jobs``.
    """

    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = Path(directory or os.environ.get("JOB_STORE_PATH", "data/jobs"))
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, job_id: str) -> Path:
        return self.directory / f"{job_id}.json"

    def create_job(self, job: Job) -> Job:
        with self._lock:
            if self._path(job.job_id).exists():
                raise ValueError(f"job {job.job_id} already exists")
            self._write(job)
        return job

    def update_job(self, job: Job) -> Job:
        job.touch()
        with self._lock:
            self._write(job)
        return job

    def _write(self, job: Job) -> None:
        self._path(job.job_id).write_text(json.dumps(job.to_dict()), encoding="utf-8")

    def get_job(self, job_id: str) -> Job | None:
        path = self._path(job_id)
        if not path.exists():
            return None
        return Job.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def list_jobs(self) -> list[Job]:
        jobs: list[Job] = []
        for path in self.directory.glob("*.json"):
            try:
                jobs.append(Job.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (json.JSONDecodeError, KeyError):  # pragma: no cover - corrupt file
                continue
        return jobs


__all__ = [
    "InMemoryJobStore",
    "Job",
    "JobState",
    "JobStore",
    "JsonFileJobStore",
]
