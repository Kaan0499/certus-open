import { Link } from 'react-router-dom';
import { CircleCheck, TriangleAlert } from 'lucide-react';
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { buttonVariants } from '@/components/ui/button-styles';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { usePipeline } from '@/state/PipelineContext';
import { isContactable, type Supplier } from '@/types/contracts';
import { ErrorBanner, SkeletonRows } from '@/screens/review/ReviewShared';
import { t } from '@/lib/i18n';
import { sourceLabel, tradeNames } from './trades';
import { SupplierDirectory } from './SupplierDirectory';

function ortLabel(s: Supplier): string {
  const parts = [s.postal_code, s.city].filter((p) => p?.trim());
  return parts.length > 0 ? parts.join(' ') : '—';
}

function kontaktLabel(s: Supplier): string {
  const lines = [s.email, s.phone].filter((v) => v?.trim());
  return lines.length > 0 ? lines.join(' · ') : '—';
}

/**
 * Lieferanten screen: the suppliers matched into the current tender (real
 * data from the pipeline) and the Lieferantenverzeichnis (CRUD, [GAP]).
 * Swiss Ledger register: hairline ledger tables, contactable state as tint +
 * icon + label chip (never color alone), zero brand accent.
 */
export function SuppliersScreen() {
  return (
    <div className="grid gap-4">
      <header className="grid gap-1">
        <h1 className="font-display text-xl font-semibold text-ink">{t('suppliers.title')}</h1>
        <p className="text-[13px] text-ink-2">{t('suppliers.subtitle')}</p>
      </header>
      <TenderSuppliers />
      <SupplierDirectory />
    </div>
  );
}

/**
 * Section A — real supplier data from the pipeline (usePipeline().suppliers):
 * suppliers matched into the current tender, available once a pipeline has
 * been processed. Never fabricated.
 */
function TenderSuppliers() {
  const { suppliers, loading, error, errorDetail, refresh } = usePipeline();

  return (
    <Card className="overflow-hidden border-rule bg-surface">
      <CardHeader className="px-4 py-3">
        <CardTitle className="font-display text-[13px] font-semibold text-ink">
          {t('suppliers.matched.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">
          {t('suppliers.matched.desc')}
        </CardDescription>
      </CardHeader>

      {loading && suppliers.length === 0 ? (
        <Table aria-label={t('suppliers.matched.loadingAria')} aria-busy="true">
          <TableBody>
            <SkeletonRows rows={5} cols={6} />
          </TableBody>
        </Table>
      ) : error ? (
        <div className="px-4 pb-3">
          <ErrorBanner message={error} detail={errorDetail} onRetry={() => void refresh()} />
        </div>
      ) : suppliers.length === 0 ? (
        <div className="grid justify-items-center gap-2 px-4 py-14 text-center">
          <p className="font-display text-base font-semibold text-ink">
            {t('suppliers.matched.empty')}
          </p>
          <p className="text-sm text-ink-2">{t('suppliers.matched.emptyHint')}</p>
          <Link
            to="/pipeline"
            className={buttonVariants({ variant: 'outline', size: 'sm', className: 'mt-2' })}
          >
            {t('compliance.notRun.action')}
          </Link>
        </div>
      ) : (
        <Table aria-label={t('suppliers.matched.title')}>
          <TableHeader>
            <TableRow>
              <TableHead scope="col" className="h-9">
                {t('suppliers.col.name')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('suppliers.col.trades')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('suppliers.col.location')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('suppliers.col.contact')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('suppliers.col.contactable')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('suppliers.col.source')}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {suppliers.map((s) => (
              <TenderSupplierRow key={s.supplier_id} supplier={s} />
            ))}
          </TableBody>
        </Table>
      )}
    </Card>
  );
}

function TenderSupplierRow({ supplier: s }: { supplier: Supplier }) {
  const contactable = isContactable(s);
  return (
    <TableRow>
      <TableCell className="px-2 py-1.5">
        <span className="block font-medium">{s.name}</span>
        <span className="data-number block text-[11px] text-ink-3">{s.supplier_id}</span>
      </TableCell>
      <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">
        {tradeNames(s.trades).join(', ') || '—'}
      </TableCell>
      <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">{ortLabel(s)}</TableCell>
      <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">{kontaktLabel(s)}</TableCell>
      <TableCell className="px-2 py-1.5">
        {contactable ? (
          <span className="inline-flex items-center gap-1 rounded-sm bg-ok-bg px-1.5 py-0.5 text-xs font-medium text-ok">
            <CircleCheck className="size-3.5 shrink-0" aria-hidden />
            {t('suppliers.col.contactable')}
          </span>
        ) : (
          <span className="inline-flex items-center gap-1 rounded-sm bg-warn-bg px-1.5 py-0.5 text-xs font-medium text-warn">
            <TriangleAlert className="size-3.5 shrink-0" aria-hidden />
            {t('suppliers.notContactable')}
          </span>
        )}
      </TableCell>
      <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">{sourceLabel(s.source)}</TableCell>
    </TableRow>
  );
}
