import { Outlet } from 'react-router-dom';
import { TopBar } from '@/components/shell/TopBar';
import { SidebarNav } from '@/components/shell/SidebarNav';
import { PipelineStepper } from '@/components/shell/PipelineStepper';
import { LvRail } from '@/components/shell/LvRail';
import { ContextPanel } from '@/components/shell/ContextPanel';
import { DemoBanner } from '@/components/shell/DemoBanner';
import { ErrorBoundary } from '@/components/shared/ErrorBoundary';
import { usePipeline } from '@/state/PipelineContext';

/**
 * The app shell: the persistent sidebar (identity + navigation, lg+), the top
 * bar with tender identity, the pipeline stepper, the LV rail (structure =
 * status), the active screen, and the Beleg/audit panel.
 */
export function AppShell() {
  const { tender, status, review, blocked } = usePipeline();
  const hasPipeline = Boolean(tender || status);
  const violations = review?.report.violations ?? status?.report?.violations ?? [];

  return (
    <div className="flex min-h-screen bg-paper">
      <SidebarNav />
      <div className="flex min-w-0 flex-1 flex-col">
        <DemoBanner />
        <TopBar
          title={tender?.title ?? null}
          auftraggeber={tender?.auftraggeber ?? null}
          sourceDocument={tender?.source_document_id ?? null}
          positionCount={tender?.position_count ?? status?.position_count ?? null}
          stage={status?.stage ?? tender?.stage ?? null}
          halted={status?.halted ?? false}
        />
        {hasPipeline && (
          <PipelineStepper
            stage={status?.stage ?? tender?.stage ?? null}
            halted={status?.halted ?? false}
            exportBlocked={blocked}
          />
        )}
        <div className="flex flex-1 items-stretch">
          {hasPipeline && (
            <LvRail violations={violations} className="hidden w-60 shrink-0 lg:block" />
          )}
          <main className="min-w-0 flex-1 px-6 py-5">
            {/* Reliability 2026-12-20: a render crash in any routed screen
                is contained here — the shell (nav, stepper, panels) stays
                alive and the user gets a German recovery banner instead of
                a blank page. */}
            <ErrorBoundary>
              <Outlet />
            </ErrorBoundary>
          </main>
          <ContextPanel className="hidden w-80 shrink-0 xl:block" />
        </div>
      </div>
    </div>
  );
}
