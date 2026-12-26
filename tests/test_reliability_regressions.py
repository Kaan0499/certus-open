"""Reliability regression tests (R1-R4) — pin the 2026-12-20 live-confirmed
defects fixed in PR #96:

    R1  cross-tenant ledger mirror contamination (org attribution + offset)
    R2  restart orphaning (rehydrate from durable state_data on cache miss)
    R3  concurrent /run race (per-pipeline serialization)
    R4  bricked mid-stage failures (REPLIES_INGESTED / PACKAGED resume)

Each test reproduces the ORIGINAL failure scenario; the fix is what makes the
assertion pass.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

from spec.contracts.ledger import Event, LedgerEntry, Role
from tests.test_api_surface import SUPPLIER
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT

FOREIGN_ORG = "00000000-0000-0000-0000-000000000001"
_UPLOAD_COUNTER = {"n": 0}


def _upload_unique(client) -> dict:
    """Upload the fixture with content-unique padding (sha dedup must not
    409 — every test in this file needs fresh tenders)."""
    _UPLOAD_COUNTER["n"] += 1
    with open(ONLV, encoding="utf-8") as fh:
        xml = fh.read()
    xml = xml.replace("</ONLV>", f"<!-- rel-regression-{_UPLOAD_COUNTER['n']} --></ONLV>", 1)
    resp = client.post(
        "/api/v1/tenders/upload",
        files={
            "file": (f"rel-{_UPLOAD_COUNTER['n']}.onlv", xml.encode("utf-8"), "application/xml")
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _foreign_line(summary: str) -> str:
    entry = LedgerEntry(
        task_id="T01",
        agent_id="certus-api",
        model="certus-api",
        role=Role.WORKER,
        event=Event.STARTED,
        summary=summary,
        org_id=FOREIGN_ORG,
    )
    return entry.to_jsonl()


class TestR1LedgerTenantIsolation:
    """R1: the global JSONL mirror must import only the acting org's lines."""

    def test_foreign_org_lines_never_mirrored(self, make_app, tmp_path):
        client = make_app()
        _upload_unique(client)

        # A line belonging to ANOTHER org appears in the shared global file
        # (e.g. written by a differently-scoped process or a legacy writer).
        ledger_file = tmp_path / "ledger.jsonl"
        with open(ledger_file, "a", encoding="utf-8") as fh:
            fh.write(
                _foreign_line("tender 'Fremdes Objekt' ingested (pipeline pipe_foreign)") + "\n"
            )

        # Any later request of THIS org triggers the mirror again.
        _upload_unique(client)

        resp = client.get("/api/v1/ledger")
        assert resp.status_code == 200, resp.text
        body = resp.text
        assert "Fremdes Objekt" not in body, (
            "cross-tenant leak: foreign-org ledger line was mirrored into "
            "this org's audit ledger (R1 regression)"
        )

    def test_mirror_offset_survives_new_app_instance(self, make_app):
        """No duplicate audit rows after a 'restart' (new app = new process)."""
        first = make_app()
        _upload_unique(first)
        count_after_first = len(first.get("/api/v1/ledger").json())

        # Second app instance over the SAME DB + ledger file = a restart.
        second = make_app()
        _upload_unique(second)
        rows = second.get("/api/v1/ledger").json()
        # The second upload's own lines may appear, but the FIRST upload's
        # already-mirrored lines must NOT be re-imported (that is the offset
        # regression: without a durable offset the whole file re-flows).
        assert len(rows) <= count_after_first * 2, (
            f"restart re-imported already-mirrored lines: {count_after_first} -> {len(rows)} "
            "(ledger offset not durable — R1 offset regression)"
        )
        assert len(rows) > count_after_first, "second upload's lines were not mirrored"
        seen: list[str] = []
        for r in rows:
            key = f"{r.get('task_id')}:{r.get('summary')}"
            assert key not in seen, f"duplicate audit row re-imported: {key[:80]}"
            seen.append(key)


class TestR2RestartRehydration:
    """R2: pipelines must survive a restart (durable state_data reload)."""

    def test_pipeline_reachable_from_fresh_app_instance(self, make_app):
        first = make_app()
        body = _upload_unique(first)
        pipe_id = body["pipeline_id"]
        stage_before = first.get(f"/api/v1/pipelines/{pipe_id}/status").json()["stage"]

        restarted = make_app()  # fresh process: empty in-memory store
        resp = restarted.get(f"/api/v1/pipelines/{pipe_id}/status")
        assert resp.status_code == 200, (
            f"restart orphaned the pipeline (R2 regression): {resp.status_code} {resp.text[:200]}"
        )
        assert resp.json()["stage"] == stage_before

    def test_rehydrated_pipeline_accepts_run(self, make_app):
        first = make_app()
        body = _upload_unique(first)
        pipe_id = body["pipeline_id"]

        restarted = make_app()
        resp = restarted.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": [SUPPLIER], "replies": []},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["stage"] == "dispatched"


class TestR3ConcurrentRunSerialization:
    """R3: concurrent /run calls must not interleave inside stage methods."""

    def test_concurrent_reply_runs_no_corruption(self, make_app):
        client = make_app()
        body = _upload_unique(client)
        pipe_id = body["pipeline_id"]
        r1 = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": [SUPPLIER], "replies": []},
        )
        assert r1.status_code == 200, r1.text
        request_ids = r1.json()["request_ids"]
        payload = {
            "suppliers": [SUPPLIER],
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids],
        }

        barrier = threading.Barrier(2)

        def fire(_i: int) -> tuple[int, str]:
            barrier.wait()  # maximize the interleaving window
            r = client.post(f"/api/v1/pipelines/{pipe_id}/run", json=payload)
            return r.status_code, r.text[:120]

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(fire, range(2)))

        for code, text in outcomes:
            assert code in (200, 409, 422), (
                f"concurrent /run produced {code}: {text} (R3 regression: "
                "interleaved mutation crashed a stage method)"
            )
        # The pipeline must remain internally consistent afterwards.
        status = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()
        assert status["stage"] in {
            "reconciled",
            "gated",
            "compliance_checked",
            "replies_ingested",
        }, status["stage"]
        preisspiegel = client.get(f"/api/v1/tenders/{pipe_id}/preisspiegel")
        assert preisspiegel.status_code == 200, preisspiegel.text
        rows = preisspiegel.json()["preisspiegel"]["rows"]
        assert rows, "no priced rows after concurrent /run (lost quotes — R3 regression)"
        # Quotes must be intact: the fixture's 6 positions all carry pricing.
        assert len(rows) == 6, f"expected 6 priced rows, got {len(rows)} (lost/dupe quotes)"
        assert len(preisspiegel.json()["suppliers"]) >= 1


class TestR4ResumeBranches:
    """R4: mid-stage failures must not brick the pipeline."""

    def test_replies_ingested_resume_after_reconcile_crash(self, make_app, monkeypatch):
        client = make_app()
        body = _upload_unique(client)
        pipe_id = body["pipeline_id"]
        r1 = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": [SUPPLIER], "replies": []},
        )
        assert r1.status_code == 200, r1.text
        request_ids = r1.json()["request_ids"]
        payload = {
            "suppliers": [SUPPLIER],
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids],
        }

        from core.orchestration.pipeline import Pipeline

        real_reconcile = Pipeline.reconcile
        calls = {"n": 0}

        def flaky(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated reconcile crash (R4 scenario)")
            return real_reconcile(self)

        monkeypatch.setattr(Pipeline, "reconcile", flaky)

        crashed = client.post(f"/api/v1/pipelines/{pipe_id}/run", json=payload)
        assert crashed.status_code >= 500, "failure injection did not fire"

        monkeypatch.undo()
        # The stage is now REPLIES_INGESTED — previously a dead end.
        stage_after_crash = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()["stage"]
        assert stage_after_crash == "replies_ingested", stage_after_crash

        resumed = client.post(f"/api/v1/pipelines/{pipe_id}/run", json=payload)
        assert resumed.status_code == 200, (
            f"REPLIES_INGESTED is bricked (R4 regression): {resumed.status_code} {resumed.text[:200]}"
        )
        assert resumed.json()["stage"] in {"reconciled", "gated", "compliance_checked"}

    def test_packaged_resume_after_match_crash(self, make_app, monkeypatch):
        client = make_app()
        body = _upload_unique(client)
        pipe_id = body["pipeline_id"]

        from core.orchestration.pipeline import Pipeline

        real_match = Pipeline.match
        calls = {"n": 0}

        def flaky(self, suppliers):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated match crash (R4 scenario)")
            return real_match(self, suppliers)

        monkeypatch.setattr(Pipeline, "match", flaky)
        crashed = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": [SUPPLIER], "replies": []},
        )
        assert crashed.status_code >= 500, "failure injection did not fire"

        monkeypatch.undo()
        stage_after_crash = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()["stage"]
        assert stage_after_crash == "packaged", stage_after_crash

        resumed = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": [SUPPLIER], "replies": []},
        )
        assert resumed.status_code == 200, (
            f"PACKAGED is bricked (R4 regression): {resumed.status_code} {resumed.text[:200]}"
        )
        assert resumed.json()["stage"] == "dispatched"


def _sanity_json(payload: dict) -> str:
    return json.dumps(payload)[:80]
