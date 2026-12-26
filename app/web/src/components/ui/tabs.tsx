import * as React from 'react';
import { cn } from '@/lib/utils';

type TabsContextValue = {
  value: string;
  onChange: (value: string) => void;
  registerTrigger: (entry: TriggerEntry) => number;
  unregisterTrigger: (value: string) => void;
  registerPanel: (id: string) => number;
  unregisterPanel: (id: string) => void;
  triggerIndexForId: (id: string) => number;
  triggerCount: () => number;
  panelIdForTriggerIndex: (index: number) => string | undefined;
  triggerIdForPanelIndex: (index: number) => string | undefined;
  panelIndexForId: (id: string) => number;
  focusTrigger: (index: number) => void;
};

interface TriggerEntry {
  value: string;
  id: string;
  el: HTMLButtonElement | null;
}

const TabsContext = React.createContext<TabsContextValue | null>(null);

function useTabs() {
  const ctx = React.useContext(TabsContext);
  if (!ctx) throw new Error('Tabs components must be used inside <Tabs>');
  return ctx;
}

export interface TabsProps {
  value: string;
  onValueChange: (value: string) => void;
  children: React.ReactNode;
  className?: string;
}

function Tabs({ value, onValueChange, children, className }: TabsProps) {
  const [triggerReg, setTriggerReg] = React.useState<TriggerEntry[]>([]);
  const [panelReg, setPanelReg] = React.useState<string[]>([]);
  const triggerRef = React.useRef<TriggerEntry[]>([]);
  const panelStateRef = React.useRef<string[]>([]);

  const registerTrigger = React.useCallback((entry: TriggerEntry): number => {
    const next = triggerRef.current.filter((t) => t.value !== entry.value);
    next.push(entry);
    triggerRef.current = next;
    setTriggerReg([...next]);
    return next.length - 1;
  }, []);

  const unregisterTrigger = React.useCallback((v: string) => {
    triggerRef.current = triggerRef.current.filter((t) => t.value !== v);
    setTriggerReg([...triggerRef.current]);
  }, []);

  const registerPanel = React.useCallback((id: string): number => {
    const next = panelStateRef.current.filter((p) => p !== id);
    next.push(id);
    panelStateRef.current = next;
    setPanelReg([...next]);
    return next.length - 1;
  }, []);

  const unregisterPanel = React.useCallback((id: string) => {
    panelStateRef.current = panelStateRef.current.filter((p) => p !== id);
    setPanelReg([...panelStateRef.current]);
  }, []);

  const ctx = React.useMemo<TabsContextValue>(
    () => ({
      value,
      onChange: onValueChange,
      registerTrigger,
      unregisterTrigger,
      registerPanel,
      unregisterPanel,
      triggerIndexForId: (id) => triggerReg.findIndex((t) => t.id === id),
      triggerCount: () => triggerReg.length,
      panelIdForTriggerIndex: (index) => panelReg[index],
      triggerIdForPanelIndex: (index) => triggerReg[index]?.id,
      panelIndexForId: (id) => panelReg.findIndex((p) => p === id),
      focusTrigger: (index) => {
        const entry = triggerReg[index];
        if (!entry) return;
        entry.el?.focus();
        onValueChange(entry.value);
      },
    }),
    [
      value,
      onValueChange,
      registerTrigger,
      unregisterTrigger,
      registerPanel,
      unregisterPanel,
      triggerReg,
      panelReg,
    ],
  );

  return (
    <TabsContext.Provider value={ctx}>
      <div data-slot="tabs" className={cn('flex flex-col gap-4', className)}>
        {children}
      </div>
    </TabsContext.Provider>
  );
}

function TabsList({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      data-slot="tabs-list"
      role="tablist"
      className={cn(
        'inline-flex h-9 w-fit items-center justify-center rounded-lg bg-muted p-1 text-muted-foreground',
        className,
      )}
      {...props}
    />
  );
}

export interface TabsTriggerProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  value: string;
}

function TabsTrigger({ className, value, ...props }: TabsTriggerProps) {
  const ctx = useTabs();
  const selected = ctx.value === value;
  const id = React.useId();
  const elRef = React.useRef<HTMLButtonElement | null>(null);

  React.useEffect(() => {
    ctx.registerTrigger({ value, id, el: elRef.current });
    return () => ctx.unregisterTrigger(value);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, id]);

  return (
    <button
      data-slot="tabs-trigger"
      role="tab"
      aria-selected={selected}
      aria-controls={ctx.panelIdForTriggerIndex(ctx.triggerIndexForId(id))}
      data-state={selected ? 'active' : 'inactive'}
      onClick={() => ctx.onChange(value)}
      onKeyDown={(e) => {
        const keys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'];
        if (!keys.includes(e.key)) return;
        e.preventDefault();
        const idx = ctx.triggerIndexForId(id);
        const count = ctx.triggerCount();
        if (idx < 0 || count <= 0) return;
        if (e.key === 'Home') ctx.focusTrigger(0);
        else if (e.key === 'End') ctx.focusTrigger(count - 1);
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
          ctx.focusTrigger((idx - 1 + count) % count);
        } else {
          ctx.focusTrigger((idx + 1) % count);
        }
      }}
      tabIndex={selected ? 0 : -1}
      ref={(el) => {
        elRef.current = el;
      }}
      className={cn(
        'inline-flex h-7 shrink-0 items-center justify-center gap-1.5 rounded-md px-3 text-sm font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 outline-none disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0',
        selected ? 'bg-background text-foreground' : 'hover:bg-background/60 hover:text-foreground',
        className,
      )}
      {...props}
    />
  );
}

function TabsPanel({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  const ctx = useTabs();
  const id = React.useId();

  React.useEffect(() => {
    ctx.registerPanel(id);
    return () => ctx.unregisterPanel(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Index derived from the registration arrays (no local state, no
  // setState-in-effect): the provider re-renders when a panel registers.
  const panelIndex = ctx.panelIndexForId(id);

  return (
    <div
      data-slot="tabs-panel"
      role="tabpanel"
      aria-labelledby={panelIndex >= 0 ? ctx.triggerIdForPanelIndex(panelIndex) : undefined}
      className={cn('w-full', className)}
      {...props}
    />
  );
}

export { Tabs, TabsList, TabsTrigger, TabsPanel };
