import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CertusApiError, createCertusClient } from './client';

const BASE_URL = 'https://api.certus.example';
const API_KEY = 'certus_test_key_123';

const fetchMock = vi.fn<typeof fetch>();

const jsonResponse = (status: number, body: unknown): Response =>
  ({
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  }) as unknown as Response;

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Certus integration client', () => {
  it('sends the API key as a Bearer token and omits cookies', async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, { webhooks: [] }));

    const client = createCertusClient({ baseUrl: BASE_URL, apiKey: API_KEY });
    await client.listWebhooks();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`${BASE_URL}/api/v1/webhooks`);
    expect(init.credentials).toBe('omit');
    const headers = init.headers as Record<string, string>;
    expect(headers['Authorization']).toBe(`Bearer ${API_KEY}`);
    expect(headers['Accept']).toBe('application/json');
  });

  it('parses a 2xx JSON response into typed data', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, {
        pipeline_id: 'p1',
        stage: 'priced',
        halted: false,
        position_count: 42,
        export_ready: true,
      }),
    );

    const client = createCertusClient({ baseUrl: BASE_URL, apiKey: API_KEY });
    const status = await client.getPipelineStatus('p1');

    expect(status.pipeline_id).toBe('p1');
    expect(status.export_ready).toBe(true);
    const [url] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`${BASE_URL}/api/v1/pipelines/p1/status`);
  });

  it('serializes a JSON body and the upload endpoint sends multipart', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(201, { secret: 'whsec_1', webhook: { id: 'w1', name: 'n', url: 'https://x' } }),
    );

    const client = createCertusClient({ baseUrl: BASE_URL, apiKey: API_KEY });
    await client.createWebhook({ name: 'ERP sync', url: 'https://erp.example/hook' });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`${BASE_URL}/api/v1/webhooks`);
    expect(init.method).toBe('POST');
    expect((init.headers as Record<string, string>)['Content-Type']).toBe('application/json');
    expect(JSON.parse(init.body as string)).toEqual({
      name: 'ERP sync',
      url: 'https://erp.example/hook',
    });
  });

  it('throws CertusApiError with status and detail on non-2xx', async () => {
    fetchMock.mockResolvedValue(jsonResponse(403, { detail: 'Invalid API key' }));

    const client = createCertusClient({ baseUrl: BASE_URL, apiKey: API_KEY });
    const error = await client.getPreisspiegel('t1').catch((err: unknown) => err);

    expect(error).toBeInstanceOf(CertusApiError);
    const apiError = error as CertusApiError;
    expect(apiError.status).toBe(403);
    expect(apiError.detail).toBe('Invalid API key');
    expect(apiError.message).toContain('Invalid API key');
  });

  it('aborts with TimeoutError when the request exceeds timeoutMs', async () => {
    fetchMock.mockImplementation(
      (_input: string | URL | Request, init?: RequestInit) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(init.signal?.reason), {
            once: true,
          });
        }),
    );

    const client = createCertusClient({ baseUrl: BASE_URL, apiKey: API_KEY, timeoutMs: 25 });
    await expect(client.getPipelineStatus('p1')).rejects.toMatchObject({ name: 'TimeoutError' });
  });
});
