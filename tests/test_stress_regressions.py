"""Stress-test-driven regressions (2026-12-20 production stress pass).

Each test pins a failure the stress harness found against the live
production-shaped stack (uvicorn + JWT + Postgres + mock LLM):
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ONLV = ROOT / "tests/fixtures/onlv/multi_level.onlv"


def test_malformed_reply_text_is_typed_422_not_500(make_app):
    """Pasting reply text that is not a recognized Angebotsformat (e.g. no
    Docling source headers) must be a typed 422 — the generic mapper turned
    SourceParseError into a 500 before."""
    client = make_app(jwt_secret="0" * 32 + "rep")
    r = client.post(
        "/api/v1/auth/register",
        json={"name": "R", "email": "reply422@certus.example.com", "password": "Geheim123!"},
    )
    assert r.status_code == 201

    r = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("multi_level.onlv", ONLV.read_bytes(), "application/xml")},
    )
    assert r.status_code == 200, r.text[:200]
    pid = r.json()["pipeline_id"]

    client.post(
        "/api/v1/suppliers",
        json={
            "name": "R Bau",
            "email": "rbau@certus.example.com",
            "trades": ["Baumeisterarbeiten"],
        },
    )
    r = client.post(
        f"/api/v1/pipelines/{pid}/run",
        json={
            "suppliers": [
                {
                    "name": "R Bau",
                    "email": "rbau@certus.example.com",
                    "trades": ["Baumeisterarbeiten"],
                }
            ]
        },
    )
    assert r.status_code == 200, r.text[:200]

    views = client.get(f"/api/v1/pipelines/{pid}/requests").json()["requests"]
    assert views, "dispatch must produce requests"
    garbage = [
        {"request_id": v["request_id"], "text_export": "kein Angebot, nur Text"} for v in views
    ]
    r = client.post(f"/api/v1/pipelines/{pid}/run", json={"replies": garbage})
    assert r.status_code == 422, f"expected typed 422, got {r.status_code}: {r.text[:200]}"
    assert "Angebotsformat" in r.text
