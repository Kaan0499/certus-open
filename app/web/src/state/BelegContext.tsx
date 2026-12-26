/**
 * BelegContext — the selected "Beleg" (proof) shown in the shell's context
 * panel: citation locator, snippet, confidence, and the surrounding meta.
 * Screens call selectBeleg() when the user clicks a price or a citation.
 */

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';
import type { Citation } from '@/types/contracts';

export interface BelegMeta {
  position?: string | null;
  supplier?: string | null;
  supplierId?: string | null;
  price?: number | null;
  origin?: string | null;
  quoteId?: string | null;
  confidence?: number | null;
}

export interface BelegSelection {
  citation: Citation;
  meta: BelegMeta;
}

interface BelegContextValue {
  selection: BelegSelection | null;
  selectBeleg: (b: BelegSelection | null) => void;
}

const BelegContext = createContext<BelegContextValue | null>(null);

export function BelegProvider({ children }: { children: ReactNode }) {
  const [selection, setSelection] = useState<BelegSelection | null>(null);

  const selectBeleg = useCallback((b: BelegSelection | null) => setSelection(b), []);

  const value = useMemo(() => ({ selection, selectBeleg }), [selection, selectBeleg]);

  return <BelegContext.Provider value={value}>{children}</BelegContext.Provider>;
}

export function useBeleg(): BelegContextValue {
  const ctx = useContext(BelegContext);
  if (!ctx) throw new Error('useBeleg must be used inside <BelegProvider>');
  return ctx;
}
