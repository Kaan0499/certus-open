"""WS-5 acceptance: observability (Prometheus metrics + Sentry).

Covers:

    1. ``GET /metrics`` returns Prometheus text format with Certus counters
    2. the request instrumentation emits status-tagged counters
    3. application counters move when uploads/exports happen (and on block)
    4. Sentry is a no-op without a DSN (env-gated, non-breaking)
"""

from __future__ import annotations

from spec.contracts.packaging import Trade
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "source": "uploaded_list",
    "email": "angebote@belgor-bau.example.com",
    "trades": [t.value for t in Trade],
}


def _upload(client) -> str:
    with open(ONLV, "rb") as fh:
        resp = client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
        )
    assert resp.status_code == 200, resp.text
    return resp.json()["pipeline_id"]


def _run_to_gate(client, pipe_id: str) -> None:
    r1 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": [SUPPLIER], "replies": []},
    )
    assert r1.status_code == 200, r1.text
    rids = r1.json()["request_ids"]
    r2 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={
            "suppliers": [SUPPLIER],
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in rids],
        },
    )
    assert r2.status_code == 200, r2.text


def _scrape(client) -> str:
    # F24 (security-testing 2026-09-20): /metrics is token-gated. conftest sets
    # CERTUS_METRICS_TOKEN for the suite; scrape with it.
    import os

    token = os.environ.get("CERTUS_METRICS_TOKEN", "").strip()
    resp = client.get("/metrics", headers={"X-API-Key": token} if token else {})
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/plain")
    return resp.text


class TestMetricsEndpoint:
    def test_metrics_exposed(self, make_app):
        client = make_app()
        body = _scrape(client)
        assert "certus_http_requests_total" in body
        assert "python_" in body  # prometheus python collectors present

    def test_request_counter_tagged_by_status(self, make_app):
        client = make_app()
        vi = client.get("/api/v1/tenders/nope/review")  # 404
        assert vi.status_code == 404
        body = _scrape(client)
        assert (
            'certus_http_requests_total{method="GET",route="/api/v1/tenders/{tender_id}/review",status="404"}'
            in body
        )


class TestAppCounters:
    def test_upload_and_export_counters(self, make_app):
        client = make_app()
        pipe_id = _upload(client)
        _run_to_gate(client, pipe_id)
        client.post(
            f"/api/v1/tenders/{pipe_id}/export", json={"approved_by": "hans@certus.example.com"}
        )
        body = _scrape(client)

        def _value(name: str) -> float:
            for line in body.splitlines():
                if line.startswith(name + " "):
                    return float(line.split()[-1])
            return 0.0

        assert _value("certus_uploads_total") >= 1
        assert _value("certus_exports_total") >= 1

    def test_blocked_export_counter(self, make_app):
        client = make_app(passed=False)
        pipe_id = _upload(client)
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export", json={"approved_by": "hans@certus.example.com"}
        )
        assert resp.status_code == 409
        body = _scrape(client)
        for line in body.splitlines():
            if line.startswith("certus_export_blocks_total "):
                assert float(line.split()[-1]) >= 1
                break
        else:
            raise AssertionError("export_blocks_total not in metrics")


class TestSentry:
    def test_no_dsn_is_noop(self, monkeypatch):
        """Without a DSN, sentry_sdk is never even imported."""
        from app.api import observability

        monkeypatch.delenv("CERTUS_SENTRY_DSN", raising=False)
        monkeypatch.delenv("CERTUS_ENV", raising=False)

        real_import = __import__

        def fake_import(name, *a, **k):
            if name == "sentry_sdk":
                raise AssertionError("sentry_sdk must not be imported without a DSN")
            return real_import(name, *a, **k)

        monkeypatch.setattr("builtins.__import__", fake_import)
        assert observability.setup_sentry(None) is False

    def test_dsn_enabled_initiates(self, monkeypatch):
        import sys

        from app.api import observability

        initialized = {}

        class FakeSentry:
            @staticmethod
            def init(**kwargs):
                initialized.update(kwargs)

        monkeypatch.setitem(sys.modules, "sentry_sdk", FakeSentry)
        monkeypatch.setitem(
            observability.os.environ, "CERTUS_SENTRY_DSN", "https://x@y.ingest.sentry.io/1"
        )
        monkeypatch.setitem(observability.os.environ, "CERTUS_ENV", "production")
        assert observability.setup_sentry(None) is True
        assert initialized.get("environment") == "production"
        assert initialized.get("send_default_pii") is False
