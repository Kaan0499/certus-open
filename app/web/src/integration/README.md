# Certus Integration SDK

Typed HTTP client for external client systems (ERP, BI, custom tools) that call the
Certus REST API server-to-server. Built for the per-tenant **API key** auth
(`certus_...` bearer credentials) introduced in M1 and the outbound **HMAC-signed
webhooks** from M2.

- **Source of truth:** `docs/openapi.json` (the committed OpenAPI schema). This
  directory's `generated.ts` is derived from it and must never be edited by hand.
- **Self-contained:** only this folder + `openapi-typescript` (devDependency).
  It does not depend on the hand-rolled UI client in `src/api/` — that one stays
  untouched.
- **Zero runtime dependencies:** a thin `fetch` wrapper (~170 lines) plus generated types.

## Quick start

```ts
import { createCertusClient } from "@/integration/client";

const client = createCertusClient({
  baseUrl: "https://api.certus.example", // your Certus API origin
  apiKey: "certus_...",                  // per-tenant API key (Settings → API keys)
  timeoutMs: 30_000,                     // optional per-request timeout
});

const webhooks = await client.listWebhooks();
```

Every request sends `Authorization: Bearer <apiKey>` with `credentials: 'omit'` —
**never cookies**. This client is meant for server-to-server integration; a leaked
key grants tenant access, so treat it like a password.

## Core flow: upload → status → export

The flagship flow prices a construction tender (ÖNORM/GAEB Leistungsverzeichnis).
Exporting is **gated on human confirmation** — `approved_by` is the reviewer who
releases the priced .ONLV (the API rejects an empty name).

```ts
// 1. Upload + ingest a .ONLV tender file (multipart/form-data)
const upload = await client.uploadTender(file, "ausschreibung.onlv");
// upload.pipeline_id, upload.stage, upload.position_count

// 2. Poll the pipeline status until export is ready
let status = await client.getPipelineStatus(upload.pipeline_id);
while (!status.export_ready && !status.halted) {
  await new Promise((r) => setTimeout(r, 2000));
  status = await client.getPipelineStatus(upload.pipeline_id);
}
// status.halted → hard vetoes fired (KO violations); check status.ko_violation_codes
// status.report → compliance report snapshot

// 3. Inspect the priced position table (Preisspiegel)
const preisspiegel = await client.getPreisspiegel(upload.pipeline_id);

// 4. Export the priced .ONLV (requires human approval)
const exported = await client.exportTender(upload.pipeline_id, {
  approved_by: "jane.doe@example.com",
});
```

## Webhooks

Certus pushes lifecycle events (see `EVENT_TYPES` in `core/webhooks.py`):
`tender.ingested`, `pipeline.dispatched`, `pipeline.replies_ingested`,
`pipeline.reconciled`, `pipeline.gate_passed`, `pipeline.gate_halted`,
`pipeline.exported` (plus the `test.ping` connectivity probe).

```ts
// Register an endpoint; the signing secret is returned ONCE — store it.
const created = await client.createWebhook({
  name: "ERP sync",
  url: "https://erp.example.com/hooks/certus",
  events: ["pipeline.gate_passed", "pipeline.exported"], // [] = all events
});
const secret = created.secret; // random token_urlsafe(32), no prefix — shown only once
```

### Verifying webhook signatures

Deliveries carry these headers (exact names from `core/webhooks.py`):

| Header | Meaning |
|---|---|
| `X-Certus-Signature` | `sha256=<hex>` — HMAC-SHA256 of the **exact raw body** keyed with your secret |
| `X-Certus-Event` | Event type, e.g. `pipeline.gate_passed` |
| `X-Certus-Event-Id` | Unique delivery id (idempotency key) |
| `X-Certus-Timestamp` | Unix timestamp of delivery |

Verify with the **raw request body** (the signed bytes are the sent bytes; the body
is deterministic JSON with sorted keys — never re-serialize before hashing):

```js
import { createHmac, timingSafeEqual } from "node:crypto";

const rawBody = await request.text(); // exact bytes as sent
const expected =
  "sha256=" + createHmac("sha256", secret).update(rawBody).digest("hex");
const received = request.headers.get("X-Certus-Signature") ?? "";
const signatureOk =
  expected.length === received.length &&
  timingSafeEqual(Buffer.from(expected), Buffer.from(received));
```

Always use a constant-time comparison, and reject non-2xx with a retry if the
signature does not match.

## Error handling

Every non-2xx response throws a `CertusApiError` carrying the HTTP status and the
FastAPI error `detail`:

```ts
import { CertusApiError } from "@/integration/client";

try {
  await client.exportTender(id, { approved_by: "" });
} catch (err) {
  if (err instanceof CertusApiError) {
    console.error(err.status, err.detail); // 422 { detail: [...] } on validation errors
  }
  throw err;
}
```

Timeouts abort via `AbortSignal` and surface as a `DOMException` named
`TimeoutError` (network/abort errors from `fetch` propagate unchanged). Pass your
own `AbortSignal` through the generic `request` helper to cancel callers' requests.

## Typing model

Types are resolved from the generated `generated.ts` (`paths`, `components`,
`operations`):

- Convenience methods (`uploadTender`, `getPipelineStatus`, `getPreisspiegel`,
  `exportTender`, `listWebhooks`, `createWebhook`) are fully typed against
  `components["schemas"][...]`.
- Generic `get` / `post` / `del` infer the response type from the operation's 2xx
  JSON schema; the `path` argument is checked against `keyof paths`:

  ```ts
  // Response type inferred as components["schemas"]["TenderDetail"]:
  const tender = await client.get("/api/v1/tenders/{tender_id}");
  ```

- Escape hatch for anything untyped: `client.request<T>(method, path, options)`
  accepts a plain string path and returns `T` (default `unknown`).

Note: fields with an OpenAPI `default` are generated as **optional** (`--default-non-nullable=false`),
matching the API — the server applies the default when you omit them.

## Regenerating types

When the backend API changes:

```bash
python scripts/export_openapi.py          # refresh docs/openapi.json (repo root)
cd app/web
npm run generate:integration-types        # refresh src/integration/generated.ts
```

`docs/openapi.json` is the contract — CI fails on schema drift. Never edit
`generated.ts` or `docs/openapi.json` by hand.