"""WS-P5: observability tests.

Builds throwaway FastAPI apps with the observability wiring and proves:

- correlation-id propagation: an incoming X-Request-ID is echoed back AND is
  visible to a simulated multi-stage processing chain via the contextvar
- a missing X-Request-ID gets a freshly minted id, echoed in the response
- typed error responses: 404 HTTPException, 422 validation, 500 unhandled —
  all JSON with request_id and NEVER a traceback in the body; the real
  correlation id survives the ServerErrorMiddleware unwind
- /health, /ready (not_configured before WS-P3), /metrics (Prometheus text
  with request counters + stage durations)
- record_pipeline_stage feeds the per-stage histogram
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.observability import (
    configure_observability,
    include_routers,
    record_pipeline_stage,
    registry,
)
from app.observability.logging import current_correlation_id
from app.observability.metrics import MetricsRegistry
from app.observability.middleware import with_correlation_id


@pytest.fixture(autouse=True)
def _reset_registry() -> None:
    """Give every test a clean metrics slate (exact-count assertions)."""
    registry.reset()


class _Body(BaseModel):
    required_field: int


def _make_app() -> FastAPI:
    app = FastAPI()
    configure_observability(app)
    include_routers(app)

    @app.get("/echo")
    def echo() -> dict:
        return {"correlation_id": current_correlation_id()}

    @app.get("/missing")
    def missing() -> None:
        raise HTTPException(status_code=404, detail="nope")

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("kaboom")

    @app.post("/bad")
    def bad(body: _Body) -> dict:
        return body.model_dump()

    @app.get("/staged")
    def staged() -> dict:
        # Simulated multi-stage chain sharing one correlation id.
        stage1 = current_correlation_id()

        def stage2() -> str:
            return current_correlation_id()

        def stage3() -> str:
            return current_correlation_id()

        return {
            "stage1": stage1,
            "stage2": stage2(),
            "stage3": stage3(),
        }

    return app


# ---------------------------------------------------------------------------
# Correlation-id propagation
# ---------------------------------------------------------------------------


def test_correlation_id_echoed_and_propagates() -> None:
    client = TestClient(_make_app())
    response = client.get("/staged", headers={"X-Request-ID": "trace-abc-123"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "trace-abc-123"
    body = response.json()
    assert body["stage1"] == body["stage2"] == body["stage3"] == "trace-abc-123"


def test_correlation_id_minted_when_absent() -> None:
    client = TestClient(_make_app())
    response = client.get("/echo")
    correlation_id = response.json()["correlation_id"]
    assert correlation_id != "-"
    assert response.headers["X-Request-ID"] == correlation_id


def test_correlation_id_context_manager() -> None:
    with with_correlation_id("job-42"):
        assert current_correlation_id() == "job-42"
    # Restored after the block.
    assert current_correlation_id() == "-"


def test_multiple_requests_get_distinct_ids() -> None:
    client = TestClient(_make_app())
    first = client.get("/echo").json()["correlation_id"]
    second = client.get("/echo").json()["correlation_id"]
    assert first != second


# ---------------------------------------------------------------------------
# Typed error responses
# ---------------------------------------------------------------------------


def test_http_exception_typed() -> None:
    client = TestClient(_make_app())
    response = client.get("/missing")
    assert response.status_code == 404
    body = response.json()
    assert body["error"] == "not_found"
    assert body["detail"] == "nope"
    assert "request_id" in body


def test_validation_error_typed() -> None:
    client = TestClient(_make_app())
    response = client.post("/bad", json={"wrong_key": 1}, headers={"X-Request-ID": "v1"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "validation_error"
    assert isinstance(body["detail"], list)
    assert body["request_id"] == "v1"


def test_unhandled_error_never_leaks_traceback() -> None:
    client = TestClient(_make_app(), raise_server_exceptions=False)
    response = client.get("/boom", headers={"X-Request-ID": "boom-trace-1"})
    assert response.status_code == 500
    body = response.json()
    assert body["error"] == "internal_error"
    # The real correlation id must survive the ServerErrorMiddleware unwind.
    assert body["request_id"] == "boom-trace-1"
    assert response.headers["X-Request-ID"] == "boom-trace-1"
    text = response.text
    assert "Traceback" not in text
    assert "kaboom" not in text
    assert "observability" not in text  # no stack frames / module paths leaked


# ---------------------------------------------------------------------------
# Ops endpoints
# ---------------------------------------------------------------------------


def test_health() -> None:
    client = TestClient(_make_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_not_configured_before_ws3() -> None:
    client = TestClient(_make_app())
    response = client.get("/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["database"] in ("not_configured", "ok")  # not_configured pre-WS-P3


def test_metrics_prometheus_text() -> None:
    client = TestClient(_make_app())
    for _ in range(3):
        client.get("/echo")
    client.get("/missing")  # a 404
    # F24 (security-testing 2026-09-20): /metrics is token-gated; conftest sets
    # CERTUS_METRICS_TOKEN for the suite, so scrape with it.
    import os

    token = os.environ.get("CERTUS_METRICS_TOKEN", "").strip()
    response = client.get("/metrics", headers={"X-API-Key": token} if token else {})
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    text = response.text
    assert "# TYPE certus_http_requests_total counter" in text
    assert 'certus_http_requests_total{method="GET", path="/echo", status="200"} 3' in text
    assert 'certus_http_requests_total{method="GET", path="/missing", status="404"} 1' in text
    assert "# TYPE certus_http_request_duration_seconds histogram" in text
    assert "certus_http_request_duration_seconds_count" in text
    # The `le` label must be inside the label set (valid Prometheus syntax).
    assert 'le="+Inf"' in text
    assert "}, le=" not in text  # le must never sit outside the braces


def test_pipeline_stage_histogram() -> None:
    record_pipeline_stage("T02_packaging", 0.25)
    record_pipeline_stage("T07_compliance", 0.05)
    record_pipeline_stage("T02_packaging", 0.10)
    text = registry.render()
    assert "# TYPE certus_pipeline_stage_duration_seconds histogram" in text
    # Sorted labels: le sorts before stage.
    assert (
        'certus_pipeline_stage_duration_seconds_bucket{le="+Inf", stage="T02_packaging"} 2' in text
    )
    assert (
        'certus_pipeline_stage_duration_seconds_bucket{le="+Inf", stage="T07_compliance"} 1' in text
    )
    assert "}, le=" not in text


def test_metrics_isolated_registry() -> None:
    isolated = MetricsRegistry()
    isolated.inc_counter("custom_events", {"kind": "upload"}, amount=2)
    isolated.observe("custom_latency", {"kind": "upload"}, 0.01)
    text = isolated.render()
    assert 'custom_events{kind="upload"} 2' in text
    assert 'custom_latency_count{kind="upload"} 1' in text
    # Sorted labels: kind sorts before le.
    assert 'custom_latency_bucket{kind="upload", le="+Inf"} 1' in text
    assert "}, le=" not in text
