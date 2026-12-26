"""Stress-fix regression: concurrent uploads must never collide on ids.

The original implementation minted ``pipe_{len(store) + 1}`` from a shared
counter; two simultaneous uploads both saw the same length, both minted
``pipe_1``, and the slower insert clobbered the faster one - leaving a 404
behind for one tenant. Ids are uuid-minted now; this test pins that behavior.
"""

from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from tests.test_t10_orchestrator import ONLV


def test_concurrent_uploads_get_distinct_runnable_pipelines(make_app):
    client: TestClient = make_app()
    results: list[str] = []
    errors: list[str] = []

    def upload(idx: int) -> None:
        try:
            with open(ONLV, "rb") as fh:
                # Distinct content per thread: identical files are now a
                # 409 duplicate-upload guard (real source_file_sha dedup),
                # this test pins ID collision, not dedup.
                xml = fh.read().decode("utf-8") + f"\n<!-- upload-{idx} -->\n"
            r = client.post(
                "/api/v1/tenders/upload",
                files={"file": (f"onlv-{idx}.onlv", xml.encode("utf-8"), "application/xml")},
            )
            assert r.status_code == 200, r.text
            results.append(r.json()["pipeline_id"])
        except Exception as exc:  # noqa: BLE001 - surfaced below
            errors.append(repr(exc))

    threads = [threading.Thread(target=upload, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    assert len(results) == 6
    # THE regression: every concurrent upload minted its OWN pipeline id ...
    assert len(set(results)) == 6, f"id collision under concurrency: {sorted(results)}"
    # ... and every pipeline is still reachable (nothing was clobbered).
    for pipe_id in results:
        assert client.get(f"/api/v1/pipelines/{pipe_id}/status").status_code == 200


def test_duplicate_upload_is_409_not_a_second_tender(make_app):
    """Adversarial fix 4-A: re-uploading the SAME file is an honest 409 -
    the (org, source_file_sha) unique constraint is real now, not bypassed
    by a synthetic sha."""
    client: TestClient = make_app()
    with open(ONLV, "rb") as fh:
        xml_bytes = fh.read()
    first = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("same.onlv", xml_bytes, "application/xml")},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("same.onlv", xml_bytes, "application/xml")},
    )
    assert second.status_code == 409, second.text
    assert "bereits hochgeladen" in second.json()["detail"]
