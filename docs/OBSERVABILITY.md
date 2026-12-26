# Certus Observability

**Workstream:** WS-P5 (logging & observability).
**Status:** implemented, tested; wired into the app by the lead during final
integration (see `app/observability/wiring.py` — `configure_observability`
and `include_routers` are the two call sites).

---

## 1. Structured logging

Every log line from `app.observability.logging.get_logger(name)` is **one
JSON object per line** on stdout, so any agent (Loki, CloudWatch, Datadog,
GCP Logging) can index it without a parser.

```json
{"ts": "2026-08-01T10:00:00Z", "level": "INFO", "logger": "certus.http",
 "message": "unhandled error", "correlation_id": "7f0c...", "error_type": "RuntimeError"}
```

- `correlation_id` is always present (`"-"` outside a request).
- Extra keyword args become additional JSON fields:
  `logger.info("reply ingested", quote_id=q.quote_id, status=q.status.value)`.

## 2. Correlation ids

`RequestContextMiddleware`:
1. honors an incoming `X-Request-ID` (client-side tracing) or mints a UUID;
2. stores it in `request.state.correlation_id` **and** the
   `correlation_id_var` contextvar — every log line in the handler stack
   carries it automatically;
3. echoes it on the response `X-Request-ID` header;
4. records the request counter + duration histogram.

Background workers simulate a request context with
`with_correlation_id("job-…")`, so a multi-stage pipeline keeps **one id**
end-to-end. Verified by `test_correlation_id_echoed_and_propagates` (a
simulated stage1→stage2→stage3 chain sees the same id).

## 3. Typed error responses

`install_exception_handlers(app)` installs:

| Exception | Status | Body |
|-----------|--------|------|
| `HTTPException` | as raised | `{error, detail, request_id}` |
| `RequestValidationError` | 422 | `{error: "validation_error", detail: [{loc, msg, type}], request_id}` |
| anything else | 500 | `{error: "internal_error", detail: "…report request_id…", request_id}` |

**The traceback is logged server-side only** (with the correlation id) and
never appears in the body — `test_unhandled_error_never_leaks_traceback`
asserts a `RuntimeError` 500 body contains no `Traceback`, no message, no
stack frames. Clients quote the `request_id` when reporting failures.

## 4. Ops endpoints

| Route | Purpose | Pre-WS-P3 behavior |
|-------|---------|--------------------|
| `GET /health` | liveness | `200 {"status":"ok"}` always |
| `GET /ready` | readiness | `200 {"database":"not_configured"}` until `core.persistence` lands; then a real `SELECT 1` (503 on failure) |
| `GET /metrics` | Prometheus text | counters + histograms always |

## 5. Metrics

Dependency-free Prometheus text format (`app/observability/metrics.py`),
process-local, thread-safe:

- `certus_http_requests_total{method,path,status}` counter
- `certus_http_request_duration_seconds` histogram (default buckets)
- `certus_pipeline_stage_duration_seconds{stage}` histogram — the
  orchestrator calls `record_pipeline_stage(stage, duration)` after each
  pipeline stage (wired during integration).

Scrape `GET /metrics` (content-type `text/plain; version=0.0.4`).

## 6. Sentry

`init_sentry()` activates only when `SENTRY_DSN` is set (guarded import —
worker images without `sentry-sdk` stay clean). `send_default_pii=False`,
`traces_sample_rate=0.1`.

## 7. Wiring

The lead adds two lines to `app/api/main.py` during final integration:

```python
from app.observability import configure_observability, include_routers

configure_observability(app)  # after the app is created
include_routers(app)  # mounts /health /ready /metrics
```
