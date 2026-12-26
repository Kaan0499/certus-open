"""M3b — upload size / multipart hardening tests.

The upload endpoint must reject oversized .ONLV files with a typed 413 and
must not slurp unbounded multipart bodies into memory. A normal .ONLV must
still upload cleanly. The app is DB-backed (WS-1) and each case truncates
the shared test database before/after via the ``db_isolation`` fixture.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from tests.test_api_surface import ONLV

pytestmark = pytest.mark.usefixtures("db_isolation")

_LEGACY = Path(ONLV).read_bytes()


def _app(tmp_path, max_bytes: str, db_session_factory):
    os.environ["CERTUS_MAX_UPLOAD_BYTES"] = max_bytes
    return create_app(
        ledger_path=tmp_path / "ledger.jsonl",
        session_factory=db_session_factory,
    )


@pytest.fixture(autouse=True)
def _cleanup_env():
    yield
    os.environ.pop("CERTUS_MAX_UPLOAD_BYTES", None)


def test_oversized_upload_rejected_413(tmp_path, db_session_factory) -> None:
    """An upload over the limit gets a typed 413, not a crash."""
    client = TestClient(_app(tmp_path, "100", db_session_factory))
    resp = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("big.onlv", _LEGACY, "application/xml")},
    )
    assert resp.status_code == 413, resp.text
    assert "exceeds" in resp.json()["detail"]


def test_oversized_xml_json_body_rejected_413(tmp_path, db_session_factory) -> None:
    """The JSON body path enforces the same cap."""
    client = TestClient(_app(tmp_path, "100", db_session_factory))
    resp = client.post(
        "/api/v1/tenders/upload",
        json={"xml": _LEGACY.decode("utf-8")},
    )
    assert resp.status_code == 413, resp.text


def test_normal_upload_still_works(tmp_path, db_session_factory) -> None:
    """A normal .ONLV uploads cleanly under a generous limit."""
    client = TestClient(_app(tmp_path, str(50 * 1024 * 1024), db_session_factory))
    resp = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("multi_level.onlv", _LEGACY, "application/xml")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["position_count"] >= 1


def test_default_limit_is_generous(tmp_path, db_session_factory) -> None:
    """Without the env var, a normal upload still succeeds (default 50 MiB)."""
    os.environ.pop("CERTUS_MAX_UPLOAD_BYTES", None)
    client = TestClient(
        create_app(
            ledger_path=tmp_path / "ledger.jsonl",
            session_factory=db_session_factory,
        )
    )
    resp = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("multi_level.onlv", _LEGACY, "application/xml")},
    )
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# Logic-vuln regression: the JSON body path must be as bounded as multipart
# and must surface client errors as 4xx, never a 500 with an exception leak.
# ---------------------------------------------------------------------------


def test_malformed_json_body_is_400(tmp_path, db_session_factory) -> None:
    """Non-JSON upload bodies get a typed 400, not a 500 traceback."""
    client = TestClient(_app(tmp_path, "1000000", db_session_factory))
    resp = client.post(
        "/api/v1/tenders/upload",
        content=b"{not valid json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 400, resp.text


def test_oversized_json_body_413_before_parse(tmp_path, db_session_factory) -> None:
    """A JSON body over the cap is rejected while streaming - the raw body
    is never fully buffered into memory (same guarantee as multipart)."""
    client = TestClient(_app(tmp_path, "100", db_session_factory))
    resp = client.post(
        "/api/v1/tenders/upload",
        json={"xml": "x" * 5000},
    )
    assert resp.status_code == 413, resp.text


def test_malformed_xml_is_400_not_500(tmp_path, db_session_factory) -> None:
    """A parse-rejecting .ONLV is a 400 (client error), never a 500."""
    client = TestClient(_app(tmp_path, "1000000", db_session_factory))
    resp = client.post(
        "/api/v1/tenders/upload",
        json={"xml": "<ONLV><not-a-real-onlv/>"},
    )
    assert resp.status_code == 400, resp.text
