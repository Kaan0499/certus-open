import { useEffect, useState } from 'react';
import { fetchFeatures } from '@/api';

/**
 * Single source of truth for "does this instance run in demo mode?".
 *
 * Reads GET /features once on mount (the same endpoint the DemoBanner uses).
 * `demo` mirrors the backend's `demo_mode` flag (CERTUS_DEMO_MODE=1);
 * `ready` flips true once the fetch resolved — or failed, in which case the
 * instance is treated as non-demo so the UI never blocks on the answer.
 */
export function useDemoMode(): { demo: boolean; ready: boolean } {
  const [demo, setDemo] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchFeatures()
      .then((f) => {
        if (cancelled) return;
        setDemo(Boolean(f.demo_mode));
        setReady(true);
      })
      .catch(() => {
        // Offline/dev backend: not a demo instance, never block the UI.
        if (cancelled) return;
        setDemo(false);
        setReady(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return { demo, ready };
}
