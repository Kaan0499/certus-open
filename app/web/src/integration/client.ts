/**
 * Certus Integration SDK — typed HTTP client for external client systems.
 *
 * Thin, dependency-free fetch wrapper over the generated OpenAPI types
 * (`./generated.ts`, source of truth: `docs/openapi.json`). Authenticates
 * with a per-tenant API key (`certus_...`) via `Authorization: Bearer` —
 * no cookies, designed for server-to-server calls. See ./README.md.
 *
 * This module is intentionally separate from the hand-rolled UI client
 * in `src/api/` and must not depend on it.
 */
import type { components, paths } from './generated';

/** All schema types generated from docs/openapi.json. */
export type CertusSchemas = components['schemas'];

// Convenience aliases for the milestone endpoints (types come from generated.ts).
export type TenderUploadResponse = CertusSchemas['app__api__schemas__TenderUploadResponse'];
export type PipelineStatusResponse = CertusSchemas['PipelineStatusResponse'];
export type PreisspiegelBundle = CertusSchemas['PreisspiegelBundle'];
export type ExportRequest = CertusSchemas['ExportRequest'];
export type ExportResult = CertusSchemas['ExportResult'];
export type WebhookView = CertusSchemas['WebhookView'];
export type WebhookListResponse = CertusSchemas['WebhookListResponse'];
export type WebhookCreateRequest = CertusSchemas['WebhookCreateRequest'];
export type WebhookCreated = CertusSchemas['WebhookCreated'];

export interface CertusClientOptions {
  /** API origin, e.g. `https://api.certus.example`. Trailing slashes are trimmed. */
  baseUrl: string;
  /** Per-tenant API key (`certus_...`), sent as `Authorization: Bearer <key>`. */
  apiKey: string;
  /** Per-request timeout in milliseconds. Default: no timeout. */
  timeoutMs?: number;
}

/** Thrown for every non-2xx response. `detail` mirrors FastAPI's error body. */
export class CertusApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, detail: unknown) {
    const rendered = typeof detail === 'string' ? detail : (JSON.stringify(detail) ?? 'null');
    super(`Certus API error ${status}: ${rendered}`);
    this.name = 'CertusApiError';
    this.status = status;
    this.detail = detail;
  }
}

export type QueryParams = Record<
  string,
  string | number | boolean | ReadonlyArray<string | number | boolean> | null | undefined
>;

type HttpMethod = 'get' | 'post' | 'delete';

interface RequestOptions {
  query?: QueryParams;
  body?: unknown;
  signal?: AbortSignal;
}

/** Success (2xx) response JSON of one generated operation. */
export type JsonOf<Path extends keyof paths, M extends HttpMethod> = paths[Path][M] extends infer Op
  ? Op extends { responses: infer R }
    ? R[Extract<keyof R, 200 | 201 | 202 | 204>] extends infer Resp
      ? Resp extends { content: { 'application/json': infer Body } }
        ? Body
        : unknown
      : unknown
    : unknown
  : unknown;

/** JSON request body of one generated operation (if any). */
type RequestBodyOf<Path extends keyof paths, M extends HttpMethod> = paths[Path][M] extends infer Op
  ? Op extends { requestBody?: infer RawBody }
    ? RawBody extends { content: { 'application/json': infer Body } }
      ? Body
      : unknown
    : unknown
  : unknown;

export interface CertusClient {
  /** Generic GET; the response type defaults to the operation's 2xx JSON schema. */
  get<Path extends keyof paths & string, T = JsonOf<Path, 'get'>>(
    path: Path,
    query?: QueryParams,
  ): Promise<T>;
  /** Generic POST; body type defaults to the operation's requestBody schema. */
  post<Path extends keyof paths & string, T = JsonOf<Path, 'post'>>(
    path: Path,
    body?: RequestBodyOf<Path, 'post'>,
  ): Promise<T>;
  /** Generic DELETE. */
  del<Path extends keyof paths & string, T = JsonOf<Path, 'delete'>>(path: Path): Promise<T>;
  /** Escape hatch for paths not typed in generated.ts — fully untyped. */
  request<T = unknown>(method: HttpMethod, path: string, options?: RequestOptions): Promise<T>;
  /** POST /api/v1/tenders/upload — upload + ingest a .ONLV file (multipart). */
  uploadTender(file: Blob, filename?: string): Promise<TenderUploadResponse>;
  /** GET /api/v1/pipelines/{pipeline_id}/status — review-layer snapshot. */
  getPipelineStatus(pipelineId: string): Promise<PipelineStatusResponse>;
  /** GET /api/v1/tenders/{tender_id}/preisspiegel — priced position table. */
  getPreisspiegel(tenderId: string): Promise<PreisspiegelBundle>;
  /** POST /api/v1/tenders/{tender_id}/export — gated priced .ONLV export. */
  exportTender(tenderId: string, request: ExportRequest): Promise<ExportResult>;
  /** GET /api/v1/webhooks — this org's webhook endpoints. */
  listWebhooks(): Promise<WebhookListResponse>;
  /** POST /api/v1/webhooks — register a webhook; the signing secret is returned once. */
  createWebhook(request: WebhookCreateRequest): Promise<WebhookCreated>;
}

export function createCertusClient(options: CertusClientOptions): CertusClient {
  const baseUrl = options.baseUrl.replace(/\/+$/, '');

  const buildUrl = (path: string, query?: QueryParams): string => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query ?? {})) {
      if (value === null || value === undefined) continue;
      params.set(key, Array.isArray(value) ? value.join(',') : String(value));
    }
    const queryString = params.toString();
    return queryString ? `${baseUrl}${path}?${queryString}` : `${baseUrl}${path}`;
  };

  const parseDetail = async (response: Response): Promise<unknown> => {
    try {
      const text = await response.text();
      if (!text) return null;
      return (JSON.parse(text) as { detail?: unknown }).detail ?? null;
    } catch {
      return null;
    }
  };

  const request = async <T>(
    method: HttpMethod,
    path: string,
    requestOptions: RequestOptions = {},
  ): Promise<T> => {
    const { query, body, signal: externalSignal } = requestOptions;
    const controller = new AbortController();
    const timer =
      options.timeoutMs !== undefined && options.timeoutMs > 0
        ? setTimeout(
            () =>
              controller.abort(
                new DOMException(
                  `Certus API request timed out after ${options.timeoutMs}ms`,
                  'TimeoutError',
                ),
              ),
            options.timeoutMs,
          )
        : undefined;
    const onExternalAbort = () => controller.abort(externalSignal?.reason);
    if (externalSignal) {
      if (externalSignal.aborted) onExternalAbort();
      else externalSignal.addEventListener('abort', onExternalAbort, { once: true });
    }
    try {
      const headers: Record<string, string> = {
        Authorization: `Bearer ${options.apiKey}`,
        Accept: 'application/json',
      };
      if (
        body !== undefined &&
        !(body instanceof FormData) &&
        !(body instanceof URLSearchParams) &&
        !(typeof body === 'string')
      ) {
        headers['Content-Type'] = 'application/json';
      }
      const response = await fetch(buildUrl(path, query), {
        method: method.toUpperCase(),
        headers,
        body:
          body === undefined || body instanceof FormData || body instanceof URLSearchParams
            ? body
            : typeof body === 'string'
              ? body
              : JSON.stringify(body),
        credentials: 'omit',
        signal: controller.signal,
      });
      if (!response.ok) {
        throw new CertusApiError(response.status, await parseDetail(response));
      }
      const text = await response.text();
      return (text ? JSON.parse(text) : undefined) as T;
    } finally {
      if (timer !== undefined) clearTimeout(timer);
      if (externalSignal) externalSignal.removeEventListener('abort', onExternalAbort);
    }
  };

  return {
    get: async <Path extends keyof paths & string, T = JsonOf<Path, 'get'>>(
      path: Path,
      query?: QueryParams,
    ): Promise<T> => request<T>('get', path, { query }),
    post: async <Path extends keyof paths & string, T = JsonOf<Path, 'post'>>(
      path: Path,
      body?: RequestBodyOf<Path, 'post'>,
    ): Promise<T> => request<T>('post', path, { body }),
    del: async <Path extends keyof paths & string, T = JsonOf<Path, 'delete'>>(
      path: Path,
    ): Promise<T> => request<T>('delete', path),
    request,
    uploadTender: (file, filename) => {
      const form = new FormData();
      if (filename === undefined) form.append('file', file);
      else form.append('file', file, filename);
      return request<TenderUploadResponse>('post', '/api/v1/tenders/upload', { body: form });
    },
    getPipelineStatus: (pipelineId) =>
      request<PipelineStatusResponse>('get', `/api/v1/pipelines/${pipelineId}/status`),
    getPreisspiegel: (tenderId) =>
      request<PreisspiegelBundle>('get', `/api/v1/tenders/${tenderId}/preisspiegel`),
    exportTender: (tenderId, exportRequest) =>
      request<ExportResult>('post', `/api/v1/tenders/${tenderId}/export`, {
        body: exportRequest,
      }),
    listWebhooks: () => request<WebhookListResponse>('get', '/api/v1/webhooks'),
    createWebhook: (createRequest) =>
      request<WebhookCreated>('post', '/api/v1/webhooks', { body: createRequest }),
  };
}
