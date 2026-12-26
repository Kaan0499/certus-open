import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchFeatures } from '@/api';
import { useDemoMode } from '@/hooks/useDemoMode';

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>();
  return {
    ...actual,
    fetchFeatures: vi.fn(),
  };
});

describe('useDemoMode', () => {
  beforeEach(() => {
    vi.mocked(fetchFeatures).mockReset();
  });

  it('reports demo=true once the backend reports demo_mode', async () => {
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: {}, demo_mode: true });
    const { result } = renderHook(() => useDemoMode());

    // Not ready before the fetch resolves — and not demo meanwhile.
    expect(result.current.ready).toBe(false);
    expect(result.current.demo).toBe(false);

    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(result.current.demo).toBe(true);
  });

  it('reports demo=false when demo_mode is off', async () => {
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: {} });
    const { result } = renderHook(() => useDemoMode());

    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(result.current.demo).toBe(false);
  });

  it('degrades to demo=false (ready=true) when the features fetch fails', async () => {
    vi.mocked(fetchFeatures).mockRejectedValue(new Error('offline'));
    const { result } = renderHook(() => useDemoMode());

    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(result.current.demo).toBe(false);
  });
});
