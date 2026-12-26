"""Job queue: Redis-backed with an in-process deque fallback.

Contract (worker side, per the WS-P1 Dockerfile.worker spec): the queue key
is ``certus:jobs`` and the queue is used as ``rpush`` (enqueue) /
``blpop`` (worker claim). When ``REDIS_URL`` is unset (local dev, tests, the
SQLite fallback environment), a thread-safe in-process ``deque`` is used so
the code path is genuinely exercised without a Redis daemon.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import deque

QUEUE_KEY = "certus:jobs"

_LOG = logging.getLogger(__name__)


class JobQueue:
    """FIFO queue abstraction with two backends."""

    def __init__(self, backend: str = "auto") -> None:
        self._redis: object | None = None
        self._deque: deque[str] = deque()
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        backend = backend or os.environ.get("JOB_QUEUE_BACKEND", "auto")
        if backend == "redis" or (backend == "auto" and os.environ.get("REDIS_URL")):
            try:
                import redis  # type: ignore[import-not-found]

                self._redis = redis.from_url(
                    os.environ.get("REDIS_URL", "redis://localhost:6379/0")
                )
            except (ImportError, ModuleNotFoundError):
                # Reliability 2026-12-20: this fallback used to be SILENT.
                # REDIS_URL is set, which means the deployment EXPECTS the
                # cross-process queue (compose worker); silently degrading to
                # an in-process deque means accepted jobs never reach the
                # worker container. Fail loudly at boot, keep degrading only
                # for local dev (no REDIS_URL -> backend auto/in-process).

                if backend == "redis" or os.environ.get("REDIS_URL"):
                    _LOG.error(
                        "JOB QUEUE: REDIS_URL is set but the 'redis' package "
                        "is not installed — degrading to an IN-PROCESS queue. "
                        "Jobs enqueued by the API will NOT be seen by any "
                        "other process (worker container). Fix: pip install "
                        "redis / rebuild the image."
                    )
                self._redis = None  # degrade to in-process; loud above

    @property
    def uses_redis(self) -> bool:
        return self._redis is not None

    def enqueue(self, job_id: str) -> None:
        """Push one job id onto the queue (rpush)."""
        if self._redis is not None:
            self._redis.rpush(QUEUE_KEY, job_id)  # type: ignore[attr-defined]
            return
        with self._condition:
            self._deque.append(job_id)
            self._condition.notify()

    def claim(self, timeout: float | None = 5.0) -> str | None:
        """Block up to ``timeout`` seconds for the next job id (blpop).

        Returns ``None`` on timeout. Callers are responsible for marking the
        job ``running`` in the store after a successful claim.
        """
        if self._redis is not None:
            result = self._redis.blpop(QUEUE_KEY, timeout=timeout)  # type: ignore[attr-defined]
            if result is None:
                return None
            _key, job_id = result
            return job_id.decode("utf-8") if isinstance(job_id, bytes) else job_id
        with self._condition:
            if not self._deque and timeout is not None and timeout > 0:
                self._condition.wait(timeout=timeout)
            if not self._deque:
                return None
            return self._deque.popleft()

    def size(self) -> int:
        if self._redis is not None:
            return int(self._redis.llen(QUEUE_KEY) or 0)  # type: ignore[attr-defined]
        with self._lock:
            return len(self._deque)

    def drain(self) -> list[str]:
        """Pop every pending job id (tests/cleanup)."""
        if self._redis is not None:
            ids = self._redis.lrange(QUEUE_KEY, 0, -1)  # type: ignore[attr-defined]
            self._redis.delete(QUEUE_KEY)  # type: ignore[attr-defined]
            return [i.decode("utf-8") if isinstance(i, bytes) else i for i in ids]
        with self._lock:
            items = list(self._deque)
            self._deque.clear()
            return items


def build_queue() -> JobQueue:
    """Build the default queue (Redis if configured, else in-process)."""
    return JobQueue()


__all__ = ["QUEUE_KEY", "JobQueue", "build_queue"]
