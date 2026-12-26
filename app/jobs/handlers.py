"""Job handlers.

The single production handler today is ``docling_ingest`` (WS-P6):

- If the payload carries a **raw file path** (``raw_path``) instead of a
  pre-extracted ``text_export``, the handler requires the ``docling`` ML
  stack on the worker. Docling is deliberately NOT installed in this
  environment (heavy ML deps, runs on a native-PC worker); the guarded
  import makes the job end ``blocked`` with error
  ``docling_unavailable_on_worker``. The full wiring is still built and
  tested — this is the flagged path.
- If the payload carries a pre-extracted ``text_export`` (the normal flow),
  the handler runs the REAL ``response_ingest.ingest_reply`` extractor on it
  with the injected ``model_call``. Grounding rules are preserved exactly:
  a missing citation makes a line UNGROUNDED and it can never flow
  downstream (the frozen contract enforces this — this handler does not
  weaken it). Ungrounded rows stay visible in the ``ExtractionResult``
  (counted in ``ungrounded_lines``), never dropped, never coerced.
- **Zero LV positions is a wiring error, not a successful empty quote**: if
  a ``text_export`` job has no positions to map against, the handler raises
  (the worker marks the job ``failed``) instead of silently succeeding with
  0 grounded lines.
- The resulting ``SupplierQuote`` is persisted through a ``QuoteSink``
  (WS-P3 wires the DB-backed implementation behind the same interface).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from spec.contracts.supplier import PriceRequest, SupplierQuote


class DoclingUnavailableError(Exception):
    """Raised when a job needs docling but the worker lacks it."""


class QuoteSink(Protocol):
    """Persistence point for SupplierQuote records (DB impl in WS-P3)."""

    def save_quote(self, quote: SupplierQuote) -> str:
        """Persist a quote; returns its storage id."""


class InMemoryQuoteSink:
    """In-memory sink (default until WS-P3 wires a DB-backed one)."""

    def __init__(self) -> None:
        self._quotes: dict[str, SupplierQuote] = {}

    def save_quote(self, quote: SupplierQuote) -> str:
        self._quotes[quote.quote_id] = quote
        return quote.quote_id

    def get(self, quote_id: str) -> SupplierQuote | None:
        return self._quotes.get(quote_id)

    def list(self) -> list[SupplierQuote]:
        return list(self._quotes.values())


def _resolve_request(payload: dict, request_resolver) -> PriceRequest:
    """Resolve the PriceRequest this reply answers.

    ``request_resolver`` is injected by the lead (or a test) because the
    dispatched requests live in the orchestrator pipeline, which this
    workstream must not import (file-contention rule).
    """
    request_id = payload.get("request_id") or payload.get("token")
    if not request_id:
        raise ValueError("docling_ingest payload requires request_id or token")
    request = request_resolver(request_id)
    if request is None:
        raise ValueError(f"no dispatched PriceRequest for {request_id!r}")
    return request


def docling_ingest(
    job_id: str,
    payload: dict,
    *,
    model_call: Callable[[str, str], str],
    request_resolver: Callable[[str], PriceRequest | None],
    quote_sink: QuoteSink,
    lv_positions: list | None = None,
) -> dict:
    """Run one reply through the ingestion path.

    Returns a compact result dict::

        {"status": "succeeded", "quote_id": ..., "grounded_lines": n,
         "ungrounded_lines": n, "quote_status": "parsed"}

    Raises ``DoclingUnavailableError`` when a raw file needs docling on a
    worker that lacks it — the job runner maps that to ``blocked``.
    """
    text_export = payload.get("text_export")
    if not text_export:
        raw_path = payload.get("raw_path")
        if not raw_path:
            raise ValueError("docling_ingest payload requires text_export or raw_path")
        # Docling is a heavy ML stack that runs on a native-PC worker; it is
        # deliberately not installed in this environment.
        try:
            import docling  # type: ignore[import-not-found]  # noqa: F401
        except (ImportError, ModuleNotFoundError) as exc:
            raise DoclingUnavailableError("docling_unavailable_on_worker") from exc
        raise NotImplementedError(
            "raw-file conversion on this worker is not wired; ship text_export instead"
        )

    from domains.construction.response_ingest import ingest_reply

    request = _resolve_request(payload, request_resolver)
    positions = lv_positions if lv_positions is not None else payload.get("lv_positions") or []
    if not positions:
        # The integrated path always has tender positions; an empty set here
        # means the lv_position_resolver was not wired, the tender is unknown,
        # or the payload carried an empty list. A quote with zero positions to
        # map against would silently produce 0 grounded lines — fail loudly.
        raise ValueError(
            "docling_ingest has no LV positions available to map against; "
            "the lv_position_resolver is not wired for this tender"
        )
    extraction, quote = ingest_reply(
        text_export,
        lv_positions=positions,
        request=request,
        model_call=model_call,
    )
    quote_id = quote_sink.save_quote(quote)
    return {
        "status": "succeeded",
        "quote_id": quote_id,
        "grounded_lines": len(quote.grounded_lines),
        # Ungrounded rows live in the ExtractionResult (never dropped, never
        # coerced); the frozen contract excludes them from the bid.
        "ungrounded_lines": len(extraction.ungrounded()),
        "quote_status": quote.status.value,
    }


__all__ = [
    "DoclingUnavailableError",
    "InMemoryQuoteSink",
    "QuoteSink",
    "docling_ingest",
]
