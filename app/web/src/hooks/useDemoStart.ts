import { useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { authRegister, fetchMyTenders } from '@/api';
import { toUploadResult } from '@/lib/tenders';
import { usePipeline } from '@/state/PipelineContext';

/**
 * Demo mode only: get a visitor straight to the seeded example tender.
 *
 * `openExample` opens it for the signed-in account; `startDemo` first creates
 * a throwaway account (random address on example.com, random password), so
 * nobody has to type personal data to look around.
 */
export function useDemoStart() {
  const navigate = useNavigate();
  const { openTender } = usePipeline();

  const openExample = useCallback(async () => {
    const { items } = await fetchMyTenders({ limit: 1 });
    if (items.length === 0) {
      navigate('/tenders');
      return;
    }
    openTender(toUploadResult(items[0]));
    navigate('/review');
  }, [navigate, openTender]);

  const startDemo = useCallback(async () => {
    const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) =>
      b.toString(16).padStart(2, '0'),
    ).join('');
    await authRegister({
      name: 'Demo',
      email: `demo-${id.slice(0, 10)}@example.com`,
      password: `Demo1-${id}`,
    });
    await openExample();
  }, [openExample]);

  return { openExample, startDemo };
}
