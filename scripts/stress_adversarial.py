"""Adversarial stress harness for the Certus backend.

STDLIB ONLY (urllib, threading, json, statistics) — no pip deps, no pytest.

Scenarios:
  S1  duplicate-upload race  — N threads upload the SAME .onlv body at once;
      expect >=1x200 and every other response 409 containing
      'bereits hochgeladen'; any 5xx fails.
  S2  distinct uploads       — N threads upload distinct XML variants; all 200,
      all pipeline_ids distinct.
  S3  confirm idempotency    — ingest 1 vault record, then N threads POST
      /pricing/confirm simultaneously; all 200, ONE shared feedback_id.
  S4  RFQ dedup              — two identical /pricing/rfq calls from the same
      tenant return the same request_id.
  S5  read-mix soak          — for CERTUS_STRESS_SECONDS (default 30) N
      threads mix GET pricing/classes + vault + outreach; per-endpoint
      p50/p95/max latency report, error rate must be 0.

Usage:
  python scripts/stress_adversarial.py [--quick]

Env:
  CERTUS_STRESS_BASE      base URL (default http://127.0.0.1:8000)
  CERTUS_STRESS_SECONDS   S5 soak duration in seconds (default 30)

Exit codes: 0 all PASS, 1 any FAIL, 2 backend unreachable.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("CERTUS_STRESS_BASE", "http://127.0.0.1:8000")
TENANT_HEADER = "X-Tenant-Id"

#: Unique per harness run: in JWT mode the authenticated user's org overrides
#: the tenant header, so uploaded content must differ per RUN or a re-run
#: would trip the duplicate-upload 409 guard before the race even starts.
RUN_TAG = uuid.uuid4().hex[:8]

# Optional JWT-mode support: when CERTUS_STRESS_EMAIL/PASSWORD are set the
# harness logs in first and replays the session cookie on every request
# (the demo/demo stack boots with require_auth=true).
SESSION_COOKIE_NAME = "certus_session"
_AUTH_COOKIE: dict[str, str] = {}


def _login_if_configured() -> None:
    email = os.environ.get("CERTUS_STRESS_EMAIL", "").strip()
    password = os.environ.get("CERTUS_STRESS_PASSWORD", "").strip()
    if not email or not password:
        return
    body = json.dumps({"email": email, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        BASE.rstrip("/") + "/api/v1/auth/login",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        set_cookie = resp.headers.get("Set-Cookie", "")
    pair = set_cookie.split(";", 1)[0].strip()
    name, _, value = pair.partition("=")
    if name != SESSION_COOKIE_NAME or not value:
        raise SystemExit(f"stress: login did not set {SESSION_COOKIE_NAME}")
    _AUTH_COOKIE[SESSION_COOKIE_NAME] = value
    print(f"stress: authenticated as {email}")


UPLOAD_PATH = "/api/v1/tenders/upload"
VAULT_INGEST_PATH = "/api/v1/vault/ingest"
VAULT_PATH = "/api/v1/vault"
CONFIRM_PATH = "/api/v1/pricing/confirm"
RFQ_PATH = "/api/v1/pricing/rfq"
CLASSES_PATH = "/api/v1/pricing/classes"
OUTREACH_PATH = "/api/v1/outreach"

# Trimmed valid variant of tests/fixtures/onlv/multi_level.onlv (ÖNORM A 2063
# shape: Kopf -> Hauptgruppe -> Obergruppe -> Leistungsgruppe ->
# Unterleistungsgruppe -> Positionen).
ONLV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="A2063" sprachcode="de">
  <Kopf>
    <Bezeichnung>Certus Stress Adversarial Probe</Bezeichnung>
    <Auftraggeber>Stadt Linz - Magistrat</Auftraggeber>
    <Waehrung>EUR</Waehrung>
  </Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="03" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub und Abtransport">
                  <Positionen>
                    <Position Nr="01" Positionsart="Grundposition">
                      <Kurztext>Aushub Maschinell</Kurztext>
                      <Menge>250,000</Menge>
                      <Einheit>m3</Einheit>
                      <LBRef>LB-HB 030</LBRef>
                    </Position>
                    <Position Nr="02" Positionsart="Eventualposition">
                      <Kurztext>Sonderbodensondierung</Kurztext>
                      <Menge>10,000</Menge>
                      <Einheit>m2</Einheit>
                      <LBRef>LB-HB 030</LBRef>
                    </Position>
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
</ONLV>"""


class _TransportError(Exception):
    """The HTTP layer itself failed (connect/reset/timeout) — never a 4xx/5xx."""


def _request(
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> tuple[int, str, float]:
    """One HTTP round-trip -> (status, body_text, elapsed_seconds)."""
    req = urllib.request.Request(BASE.rstrip("/") + path, data=body, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    if _AUTH_COOKIE:
        req.add_header("Cookie", f"{SESSION_COOKIE_NAME}={_AUTH_COOKIE[SESSION_COOKIE_NAME]}")
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (
                resp.status,
                resp.read().decode("utf-8", "replace"),
                time.perf_counter() - started,
            )
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), time.perf_counter() - started
    except (urllib.error.URLError, OSError) as exc:
        raise _TransportError(str(exc)) from exc


def _json_request(method: str, path: str, payload: dict, tenant: str) -> tuple[int, dict, float]:
    body = json.dumps(payload).encode("utf-8")
    status, text, elapsed = _request(
        method,
        path,
        body=body,
        headers={"Content-Type": "application/json", TENANT_HEADER: tenant},
    )
    try:
        return status, json.loads(text), elapsed
    except json.JSONDecodeError:
        return status, {"_raw": text}, elapsed


def _multipart_upload(filename: str, content: bytes, tenant: str) -> tuple[int, str, float]:
    boundary = "----certusstress" + uuid.uuid4().hex
    pre = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/xml\r\n\r\n"
    ).encode()
    post = f"\r\n--{boundary}--\r\n".encode()
    return _request(
        "POST",
        UPLOAD_PATH,
        body=pre + content + post,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            TENANT_HEADER: tenant,
        },
    )


def _race(worker, count: int) -> list[tuple]:
    """Fire `count` workers simultaneously behind a barrier; return their results.

    A worker result is whatever the callable returns; transport/thread failures
    come back as ("TRANSPORT_ERROR", repr) so the caller can count them.
    """
    barrier = threading.Barrier(count)
    out: list[tuple] = [("NOT_RUN", None)] * count

    def wrap(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            out[index] = worker(index)
        except Exception as exc:
            out[index] = ("TRANSPORT_ERROR", repr(exc))

    threads = [threading.Thread(target=wrap, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=180)
    return out


def _pctl(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(pct / 100.0 * len(sorted_values)))
    return sorted_values[min(rank, len(sorted_values)) - 1]


def _counts(statuses: list[str]) -> str:
    buckets: dict[str, int] = {}
    for status in statuses:
        buckets[status] = buckets.get(status, 0) + 1
    return ", ".join(f"{code}x{count}" for code, count in sorted(buckets.items()))


# -- scenarios -----------------------------------------------------------------


def s1_duplicate_upload_race(threads: int) -> tuple[bool, str, dict]:
    """Same tenant, same bytes, N racing uploads: >=1x200, rest 409, no 5xx."""
    tenant = str(uuid.uuid4())
    content = (ONLV_XML + f"\n<!-- stress-run-{RUN_TAG} -->\n").encode("utf-8")
    results = _race(lambda _i: _multipart_upload("stress.onlv", content, tenant)[:2], threads)
    statuses = [str(status) for status, _text in results]
    ok_2xx = statuses.count("200")
    conflicts = sum(
        1
        for status, text in results
        if str(status) == "409" and text is not None and "bereits hochgeladen" in text
    )
    server_errors = sum(1 for status in statuses if status.startswith("5"))
    transport = statuses.count("TRANSPORT_ERROR") + statuses.count("NOT_RUN")
    passed = ok_2xx >= 1 and conflicts == threads - ok_2xx and server_errors == 0 and transport == 0
    detail = (
        f"{_counts(statuses)} | {ok_2xx} success, {conflicts} clean 409 "
        f"('bereits hochgeladen'), {server_errors} 5xx, {transport} transport"
    )
    return (
        passed,
        detail,
        {
            "requests": threads,
            "success_200": ok_2xx,
            "conflict_409": conflicts,
            "server_errors": server_errors,
            "transport_errors": transport,
        },
    )


def s2_distinct_uploads(threads: int) -> tuple[bool, str, dict]:
    """Same tenant, N distinct XML variants: all 200, all pipeline_ids distinct."""
    tenant = str(uuid.uuid4())
    variants = [ONLV_XML + f"<!-- stress-{RUN_TAG}-{i} -->" for i in range(threads)]
    results = _race(
        lambda i: _multipart_upload(f"stress-{i}.onlv", variants[i].encode("utf-8"), tenant)[:2],
        threads,
    )
    statuses = [str(status) for status, _text in results]
    pipeline_ids: list[str] = []
    for status, text in results:
        if str(status) == "200" and text:
            try:
                pipeline_ids.append(str(json.loads(text).get("pipeline_id", "")))
            except json.JSONDecodeError:
                pipeline_ids.append("")
    distinct = len(set(pipeline_ids))
    passed = statuses.count("200") == threads and distinct == threads and all(pipeline_ids)
    detail = (
        f"{_counts(statuses)} | pipeline_ids distinct {distinct}/{threads}"
        if passed
        else f"{_counts(statuses)} | pipeline_ids distinct {distinct}/{threads} (ids={pipeline_ids})"
    )
    return passed, detail, {"requests": threads, "distinct_pipeline_ids": distinct}


def s3_confirm_idempotency_race(threads: int) -> tuple[bool, str, dict]:
    """Fixed tenant: ingest 1 record, then N racing confirms share ONE feedback_id."""
    tenant = str(uuid.uuid4())
    status, payload, _elapsed = _json_request(
        "POST",
        VAULT_INGEST_PATH,
        {
            "positions": [
                {
                    "position_text": "Stahlbeton C25/30 liefern und einbauen",
                    "gaeb_code": "01.01.07.03.01",
                    "unit": "m3",
                    "price_raw": "75.50",
                    "date": "2025-03-01",
                    "supplier": "Holu GmbH",
                }
            ]
        },
        tenant,
    )
    if status != 200 or payload.get("ingested", 0) < 1:
        return False, f"ingest failed: HTTP {status} {payload}", {"requests": 1}
    status, text, _elapsed = _request("GET", VAULT_PATH, headers={TENANT_HEADER: tenant})
    records: list = []
    if status == 200:
        try:
            records = json.loads(text).get("records", [])
        except json.JSONDecodeError:
            records = []
    if not records:
        return (
            False,
            f"vault list unusable: HTTP {status} ({len(records)} records)",
            {"requests": 2},
        )
    record_id = str(records[0].get("id", ""))
    if not record_id:
        return False, "vault record has no id", {"requests": 2}

    body = {"record_id": record_id, "price": "80.00"}
    results = _race(lambda _i: _json_request("POST", CONFIRM_PATH, body, tenant)[:2], threads)
    statuses = [str(status) for status, _payload in results]
    feedback_ids = {
        str(payload.get("feedback_id", "")) for status, payload in results if str(status) == "200"
    }
    passed = all(s == "200" for s in statuses) and len(feedback_ids) == 1 and "" not in feedback_ids
    detail = f"{_counts(statuses)} | distinct feedback_ids={len(feedback_ids)} (want exactly 1)"
    return passed, detail, {"requests": threads, "distinct_feedback_ids": len(feedback_ids)}


def s4_rfq_dedup(_threads: int) -> tuple[bool, str, dict]:
    """Identical RFQ body twice from the same tenant -> same request_id."""
    tenant = str(uuid.uuid4())
    body = {
        "position_text": "Betonpumpenzuschlag",
        "unit": "m3",
        "gaeb_code": "01.01.07.03.01",
        "vetoes": [],
        "note": None,
    }
    first_status, first, _ = _json_request("POST", RFQ_PATH, body, tenant)
    second_status, second, _ = _json_request("POST", RFQ_PATH, body, tenant)
    request_a = str(first.get("request_id", ""))
    request_b = str(second.get("request_id", ""))
    passed = (
        first_status == 200 and second_status == 200 and bool(request_a) and request_a == request_b
    )
    detail = (
        f"HTTP {first_status}/{second_status} | request_id identical="
        f"{bool(request_a) and request_a == request_b}"
    )
    return passed, detail, {"requests": 2, "request_id": request_a or "(missing)"}


def s5_read_mix_soak(threads: int, duration: float) -> tuple[bool, str, dict]:
    """Soak the read mix (classes/vault/outreach); report p50/p95/max, zero errors."""
    tenant = str(uuid.uuid4())
    endpoints = [
        ("pricing/classes", CLASSES_PATH),
        ("vault", VAULT_PATH),
        ("outreach", OUTREACH_PATH),
    ]
    latencies: dict[str, list[float]] = {name: [] for name, _ in endpoints}
    errors: dict[str, int] = {name: 0 for name, _ in endpoints}
    lock = threading.Lock()
    deadline = time.monotonic() + duration

    def worker() -> None:
        while time.monotonic() < deadline:
            for name, path in endpoints:
                try:
                    status, _text, elapsed = _request(
                        "GET", path, headers={TENANT_HEADER: tenant}, timeout=30.0
                    )
                    failed = status != 200
                except _TransportError:
                    elapsed, failed = 0.0, True
                with lock:
                    latencies[name].append(elapsed)
                    if failed:
                        errors[name] += 1

    started = time.perf_counter()
    workers = [threading.Thread(target=worker) for _ in range(threads)]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join(timeout=duration + 120)
    wall = time.perf_counter() - started

    total = sum(len(values) for values in latencies.values())
    total_errors = sum(errors.values())
    passed = total_errors == 0 and total > 0
    lines = [
        (
            f"soak {duration:.0f}s x {threads} threads -> {total} requests in {wall:.1f}s, "
            f"{total_errors} errors (must be 0)"
        )
    ]
    for name, _path in endpoints:
        values = latencies[name]
        if not values:
            lines.append(f"  GET {name:<16} no samples")
            continue
        lines.append(
            f"  GET {name:<16} n={len(values):<6} err={errors[name]:<3} "
            f"p50={statistics.median(values) * 1000:7.0f}ms "
            f"p95={_pctl(sorted(values), 95) * 1000:7.0f}ms "
            f"max={max(values) * 1000:7.0f}ms"
        )
    return passed, "\n".join(lines), {"requests": total, "errors": total_errors}


# -- driver --------------------------------------------------------------------


def _check_backend() -> None:
    try:
        status, _text, _elapsed = _request("GET", "/openapi.json", timeout=10.0)
        if status == 200:
            return
    except _TransportError:
        pass
    print("backend not reachable — start the stack first", file=sys.stderr)
    sys.exit(2)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Certus adversarial stress harness")
    parser.add_argument("--quick", action="store_true", help="skip S5 soak, halve thread counts")
    args = parser.parse_args()

    _check_backend()
    _login_if_configured()
    print(f"certus stress harness -> {BASE} ({'QUICK' if args.quick else 'FULL'})")

    quick = args.quick
    upload_threads = 4 if quick else 8
    confirm_threads = 3 if quick else 6
    soak_threads = 4 if quick else 8
    soak_seconds = max(1.0, float(os.environ.get("CERTUS_STRESS_SECONDS", "30")))

    scenarios: list[tuple[str, str, object]] = [
        ("S1", "duplicate-upload race", lambda: s1_duplicate_upload_race(upload_threads)),
        ("S2", "distinct uploads", lambda: s2_distinct_uploads(upload_threads)),
        ("S3", "confirm idempotency race", lambda: s3_confirm_idempotency_race(confirm_threads)),
        ("S4", "rfq dedup", lambda: s4_rfq_dedup(confirm_threads)),
    ]
    if not quick:
        scenarios.append(
            ("S5", "read-mix soak", lambda: s5_read_mix_soak(soak_threads, soak_seconds))
        )

    results = []
    failed = 0
    for key, title, run in scenarios:
        started = time.perf_counter()
        try:
            passed, detail, metrics = run()  # type: ignore[operator]
        except Exception as exc:
            passed, detail, metrics = False, f"scenario crashed: {exc!r}", {}
        wall = time.perf_counter() - started
        if not passed:
            failed += 1
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] {key} {title} ({wall:.1f}s) — {detail}")
        results.append(
            {
                "scenario": key,
                "title": title,
                "status": status,
                "detail": detail,
                "wall_seconds": round(wall, 3),
                "metrics": metrics,
            }
        )

    print("=" * 78)
    print(
        json.dumps(
            {
                "base": BASE,
                "quick": quick,
                "passed": len(results) - failed,
                "failed": failed,
                "results": results,
            },
            indent=2,
        )
    )
    print("=" * 78)
    print(f"TOTAL: {len(results) - failed}/{len(results)} PASS, {failed} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
