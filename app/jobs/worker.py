"""Background worker entry point.

Usage::

    python -m app.jobs.worker            # one claim loop (blocking)
    python -m app.jobs.worker --once     # claim + process exactly one job, exit

The worker is deliberately thin:

1. claim a job id from the queue (``certus:jobs``, blpop / deque fallback)
2. load the job from the store, mark it ``running`` (progress 0.1)
3. dispatch on ``job.kind`` (currently ``docling_ingest``)
4. on success -> ``succeeded`` (progress 1.0, compact JSON result)
5. on ``DoclingUnavailableError`` -> ``blocked`` (error
   ``docling_unavailable_on_worker``) — never retried, flagged loudly
6. on any other exception -> ``failed`` (error message, attempt count kept)

WS-P3 swaps a DB-backed JobStore behind the same protocol; the worker code
does not change.

``build_worker`` returns a ``Worker`` object with ``process_one(job_id)``
(deterministic, unit-testable) and ``run()`` (the blocking claim loop).
Signal registration is guarded: on win32 only a subset of signals is
registerable, so a failed registration must never crash a dev worker.

The standalone wiring (``main()``) is functional for ``docling_ingest``:

- ``model_call`` comes from ``app.api.llm_gateway.build_model_call``; when no
  API key is configured it is None and reply jobs fail loudly (designed
  guard: "worker has no model_call configured") instead of producing empty
  quotes silently.
- ``request_resolver`` reads the dispatched PriceRequest from the durable
  ``outbox_entries`` table (written by the API on every /run transition —
  matches by request_id OR the opaque supplier token).
- ``lv_position_resolver`` rehydrates the persisted pipeline state
  (``pipelines.state_data``) with the same ``restore_state`` factory the API
  persistence layer uses and returns the tender's LV positions.

The worker is optional: with no Redis and no worker running, the existing
synchronous flows are untouched.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from spec.contracts.supplier import PriceRequest

from .handlers import (
    DoclingUnavailableError,
    InMemoryQuoteSink,
    QuoteSink,
    docling_ingest,
)
from .queue import JobQueue, build_queue
from .store import InMemoryJobStore, Job, JobState, JobStore, JsonFileJobStore

#: Maximum consecutive empty claims before the loop rests briefly.
IDLE_SLEEP_SECONDS = 1.0


def _default_store() -> JobStore:
    """In-memory store for a standalone worker; WS-P3 wires the DB store."""
    if os.environ.get("JOB_STORE_PATH"):
        return JsonFileJobStore()
    return InMemoryJobStore()


def _default_ledger_path() -> Path:
    """The repo-default ledger path (same rule as app.api.main)."""
    root = Path(os.environ.get("CERTUS_ROOT", Path(__file__).resolve().parents[2]))
    return root / "tasks" / "ledger.jsonl"


def build_db_resolvers(
    database_url: str | None = None,
) -> tuple[Callable[[str], object | None], Callable[[str], list]]:
    """DB-backed ``request_resolver`` + ``lv_position_resolver`` (standalone).

    The dispatched requests and the tender's LV positions live in durable DB
    state written by the API on every /run transition: the dispatch envelopes
    in ``outbox_entries`` (one row per request, carrying the serialized
    ``PriceRequest``) and the pipeline snapshot in ``pipelines.state_data``.
    The snapshot is rehydrated with ``restore_state`` — the same factory the
    API persistence layer uses — so the worker never imports or reaches into
    the API process's in-memory orchestrator.

    The lookup key is the pipeline id (``pipe_...``, minted under a lock and
    globally unique); the worker is a trusted server-side component, not a
    tenant-facing surface. Failures raise with clear messages so the job ends
    ``failed`` loudly instead of producing an empty quote.
    """
    from core.persistence.config import CERTUS_DATABASE_URL
    from core.persistence.config import session_factory as db_session_factory
    from core.persistence.pipeline_store import restore_state

    url = database_url or CERTUS_DATABASE_URL
    sf = db_session_factory(url)

    def _load_pipeline(pipeline_id: str) -> object | None:
        from sqlalchemy import select

        from core.orchestration import Pipeline
        from db.models import PipelineRun

        with sf() as session:
            row = session.scalars(
                select(PipelineRun).where(
                    PipelineRun.state_data["pipeline_id"].as_string() == pipeline_id
                )
            ).first()
            if row is None or not row.state_data:
                return None
            pipeline = Pipeline(pipeline_id=pipeline_id, ledger_path=_default_ledger_path())
            return restore_state(row.state_data, pipeline)

    def request_resolver(request_id: str) -> PriceRequest | None:
        """Resolve a dispatched PriceRequest by request_id OR supplier token."""
        from sqlalchemy import or_, select

        from db.models import OutboxEntryRow

        with sf() as session:
            row = session.scalars(
                select(OutboxEntryRow).where(
                    or_(
                        OutboxEntryRow.request_id == request_id,
                        OutboxEntryRow.data["request"]["token"].as_string() == request_id,
                    )
                )
            ).first()
            if row is None:
                return None
            payload = (row.data or {}).get("request")
            if not payload:
                return None
            return PriceRequest.model_validate(payload)

    def lv_position_resolver(tender_id: str) -> list:
        """Resolve the tender's LV positions from the persisted pipeline state."""
        pipeline = _load_pipeline(tender_id)
        tender = getattr(pipeline, "tender", None)
        if tender is None:
            return []
        return list(tender.positions)

    return request_resolver, lv_position_resolver


class Worker:
    """A runnable worker with injected dependencies (testable)."""

    def __init__(
        self,
        *,
        store: JobStore,
        queue: JobQueue,
        model_call: Callable[[str, str], str] | None,
        request_resolver: Callable[[str], object] | None,
        quote_sink: QuoteSink,
        lv_position_resolver: Callable[[str], list] | None = None,
    ) -> None:
        self.store = store
        self.queue = queue
        self.model_call = model_call
        self.request_resolver = request_resolver
        self.quote_sink = quote_sink
        #: Resolves the LV positions for a tender_id. The standalone wiring
        #: (``main()``) injects the DB-backed resolver from
        #: ``build_db_resolvers``; without any resolver, ingestion has no
        #: positions to map against and every line stays ungrounded.
        self.lv_position_resolver = lv_position_resolver
        #: Cooperative stop flag for the claim loop (set by stop()/signals).
        #: Was never initialised — Worker.run() crashed with AttributeError on
        #: its very first loop check, so the worker has never run.
        self._stop = False

    # -- processing --------------------------------------------------------
    def process_one(self, job_id: str) -> Job | None:
        """Claim-to-finish for one job id; returns the final Job record."""
        job = self.store.get_job(job_id)
        if job is None:
            return None  # job vanished between claim and load
        job.state = JobState.RUNNING
        job.progress = 0.1
        self.store.update_job(job)
        try:
            if job.kind == "docling_ingest":
                lv_positions = None
                if self.lv_position_resolver is not None:
                    lv_positions = self.lv_position_resolver(job.payload.get("tender_id", "")) or []
                result = docling_ingest(
                    job.job_id,
                    job.payload,
                    model_call=self.model_call or _require_model_call(),
                    request_resolver=self.request_resolver or _raise_no_resolver,
                    quote_sink=self.quote_sink,
                    lv_positions=lv_positions,
                )
                job.state = JobState.SUCCEEDED
                job.progress = 1.0
                job.result = json.dumps(result)
            else:
                raise ValueError(f"unknown job kind {job.kind!r}")
        except DoclingUnavailableError as exc:
            job.state = JobState.BLOCKED
            job.error = str(exc)  # "docling_unavailable_on_worker"
        except Exception as exc:  # noqa: BLE001 - surfaced on the job record
            job.state = JobState.FAILED
            job.error = f"{type(exc).__name__}: {exc}"
        job.attempts += 1
        self.store.update_job(job)
        return job

    # -- claim loop ----------------------------------------------------------
    def run(self, idle_sleep: float = IDLE_SLEEP_SECONDS) -> int:
        """Blocking claim loop. Returns the number of jobs processed."""
        self._install_signal_handlers()
        # Heartbeat runs on its OWN daemon thread: a single long job (LLM
        # call up to CERTUS_LLM_TIMEOUT_S) must not starve the mtime and
        # trip the Docker healthcheck into restarting a busy worker.
        beat_stop = threading.Event()

        def _beat() -> None:
            while not beat_stop.is_set():
                self._write_heartbeat()
                beat_stop.wait(10.0)

        beater = threading.Thread(target=_beat, name="worker-heartbeat", daemon=True)
        beater.start()
        try:
            processed = 0
            while not self._stop:
                job_id = self.queue.claim(timeout=0.5)
                if job_id is None:
                    time.sleep(idle_sleep)
                    continue
                self.process_one(job_id)
                processed += 1
            return processed
        finally:
            beat_stop.set()
            beater.join(timeout=2.0)

    def _write_heartbeat(self) -> None:
        """Liveness signal for the Docker healthcheck (reliability 2026-12-20).

        A crashed or wedged worker (e.g. stuck inside a hung LLM call with no
        timeout) used to look identical to a busy one. The compose healthcheck
        asserts this file's mtime is fresh; a stale heartbeat fails the
        container and Docker restarts it (restart: unless-stopped).
        """
        import os
        import time as _time

        try:
            path = os.environ.get("CERTUS_WORKER_HEARTBEAT", "/tmp/certus_worker_heartbeat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(str(_time.time()))
        except OSError:
            pass  # heartbeat is best-effort; never take the worker down

    def _install_signal_handlers(self) -> None:
        """Register SIGINT/SIGTERM handlers; never crash on unsupported signals.

        On win32 only a subset of signals is registerable, so a failed
        registration (ValueError) is ignored — Ctrl+C still works via SIGINT.
        """
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, self._signal_stop)
            except (ValueError, OSError):  # pragma: no cover - platform dependent
                continue

    def _signal_stop(self, _sig=None, _frame=None) -> None:
        self._stop = True

    def stop(self) -> None:
        self._stop = True


def build_worker(
    *,
    store: JobStore | None = None,
    queue: JobQueue | None = None,
    model_call: Callable[[str, str], str] | None = None,
    request_resolver: Callable[[str], object] | None = None,
    quote_sink: QuoteSink | None = None,
    lv_position_resolver: Callable[[str], list] | None = None,
) -> Worker:
    """Assemble a Worker with injected dependencies (defaults for standalone).

    ``main()`` wires the production dependencies (env-configured ``model_call``
    plus the DB-backed resolvers from ``build_db_resolvers``); explicit
    injection always wins, so tests keep passing stubs. A worker without a
    ``model_call`` fails reply jobs loudly (designed guard) instead of
    silently producing empty quotes.
    """
    return Worker(
        store=store or _default_store(),
        queue=queue or build_queue(),
        model_call=model_call,
        request_resolver=request_resolver,
        quote_sink=quote_sink or InMemoryQuoteSink(),
        lv_position_resolver=lv_position_resolver,
    )


def _require_model_call() -> Callable[[str, str], str]:
    def _raise(_system: str, _user: str) -> str:  # pragma: no cover - guard only
        raise RuntimeError("worker has no model_call configured; reply job cannot run")

    return _raise


def _raise_no_resolver(request_id: str):  # pragma: no cover - guard only
    raise ValueError(f"no request_resolver configured; cannot resolve {request_id!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="certus-worker")
    parser.add_argument("--once", action="store_true", help="process exactly one job, then exit")
    args = parser.parse_args(argv)

    # Standalone wiring: the env-configured LLM gateway + DB-backed resolvers
    # (see module docstring). Without an API key the model_call stays None and
    # reply jobs fail loudly with the designed guard error.
    from app.api.llm_gateway import build_model_call  # stdlib-only, env-configured

    # F28 (security-testing 2026-09-20): reply jobs ingest REAL supplier
    # offers - the EU-sovereignty guard must be active (no implicit synthetic
    # default that disarms it).
    model_call = build_model_call(real_customer_data=True)
    if model_call is None:
        print(
            "certus-worker: no LLM API key configured (CERTUS_LLM_API_KEY); "
            "reply ingestion jobs will fail loudly until one is set",
            file=sys.stderr,
        )
    request_resolver, lv_position_resolver = build_db_resolvers()
    worker = build_worker(
        model_call=model_call,
        request_resolver=request_resolver,
        lv_position_resolver=lv_position_resolver,
    )
    if args.once:
        job_id = worker.queue.claim(timeout=1.0)
        if job_id is None:
            print("certus-worker: queue empty, nothing to do", file=sys.stderr)
            return 0
        job = worker.process_one(job_id)
        if job is None:
            return 1
        print(f"certus-worker: job {job.job_id} -> {job.state}", file=sys.stderr)
        return 0
    return worker.run()


if __name__ == "__main__":
    raise SystemExit(main())
