import { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, CircleCheck, CircleSlash, Pencil, Plus, Trash2 } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { deleteSupplier, fetchSuppliers } from '@/api';
import type { Supplier } from '@/types/contracts';
import { SkeletonRows } from '@/screens/review/ReviewShared';
import { t } from '@/lib/i18n';
import { tradeNames } from './trades';
import {
  supplierApiError,
  SUPPLIER_UNAVAILABLE_NOTE,
  SUPPLIER_UNAVAILABLE_TITLE,
} from './unavailable';
import { SupplierFormDialog } from './SupplierFormDialog';

type DirectoryError = { message: string; detail: string | null };

type Feedback = { tone: 'ok' | 'err'; message: string; detail?: string | null };

function ortLabel(s: Supplier): string {
  const parts = [s.postal_code, s.city].filter((p) => p?.trim());
  return parts.length > 0 ? parts.join(' ') : '—';
}

function kontaktLabel(s: Supplier): string {
  const lines = [s.email, s.phone].filter((v) => v?.trim());
  return lines.length > 0 ? lines.join(' · ') : '—';
}

/**
 * Lieferantenverzeichnis (Verwaltung) — supplier CRUD section. Wired to the
 * [GAP] supplier endpoints: fetchSuppliers/createSupplier/updateSupplier/
 * deleteSupplier. With no backend endpoint every call fails with a 404
 * ApiError and the section renders the honest "noch nicht verfügbar" state.
 * Swiss Ledger register: hairline ledger rows, active/inactive as tint +
 * icon + label chips, quiet ghost actions.
 */
export function SupplierDirectory() {
  const [suppliers, setSuppliers] = useState<Supplier[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [fetchError, setFetchError] = useState<DirectoryError | null>(null);
  const [dialog, setDialog] = useState<
    { mode: 'create'; supplier: null } | { mode: 'edit'; supplier: Supplier } | null
  >(null);
  const [deleteTarget, setDeleteTarget] = useState<Supplier | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setFetchError(null);
    try {
      const res = await fetchSuppliers();
      setSuppliers(res.suppliers);
    } catch (err) {
      setFetchError(supplierApiError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  function handleSaved(message: string) {
    setDialog(null);
    setFeedback({ tone: 'ok', message });
    void reload();
  }

  async function handleDelete() {
    if (!deleteTarget) return;
    setDeleting(true);
    setFeedback(null);
    try {
      await deleteSupplier(deleteTarget.supplier_id);
      setDeleteTarget(null);
      setFeedback({ tone: 'ok', message: t('suppliers.dir.deleted') });
      void reload();
    } catch (err) {
      setFeedback({ tone: 'err', ...supplierApiError(err) });
    } finally {
      setDeleting(false);
    }
  }

  return (
    <Card className="overflow-hidden border-rule bg-surface">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="grid gap-1">
          <CardTitle className="font-display text-[13px] font-semibold text-ink">
            {t('suppliers.dir.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">
            {t('suppliers.dir.desc')}
          </CardDescription>
        </div>
        <Button size="sm" onClick={() => setDialog({ mode: 'create', supplier: null })}>
          <Plus aria-hidden /> {t('suppliers.dir.new')}
        </Button>
      </CardHeader>

      <div className="grid gap-3 px-4 pb-4">
        {feedback &&
          (feedback.tone === 'ok' ? (
            <Alert variant="success">
              <CircleCheck className="size-4" aria-hidden />
              <AlertTitle>{feedback.message}</AlertTitle>
            </Alert>
          ) : (
            <UnavailableAlert
              message={feedback.message}
              detail={feedback.detail ?? null}
              onRetry={undefined}
            />
          ))}
      </div>

      {loading && suppliers === null ? (
        <Table aria-label={t('suppliers.dir.loadingAria')} aria-busy="true">
          <TableBody>
            <SkeletonRows rows={6} cols={7} />
          </TableBody>
        </Table>
      ) : fetchError ? (
        <div className="px-4 pb-3">
          <UnavailableAlert
            message={fetchError.message}
            detail={fetchError.detail}
            onRetry={() => void reload()}
          />
        </div>
      ) : suppliers && suppliers.length === 0 ? (
        <div className="grid justify-items-center gap-2 px-4 py-14 text-center">
          <p className="font-display text-base font-semibold text-ink">
            {t('suppliers.dir.empty')}
          </p>
          <p className="text-sm text-ink-2">{t('suppliers.dir.emptyHint')}</p>
          <Button
            size="sm"
            className="mt-2"
            onClick={() => setDialog({ mode: 'create', supplier: null })}
          >
            <Plus aria-hidden /> {t('suppliers.dir.new')}
          </Button>
        </div>
      ) : suppliers ? (
        <Table aria-label={t('suppliers.dir.title')}>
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
                {t('suppliers.col.uid')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('suppliers.col.active')}
              </TableHead>
              <TableHead scope="col" className="h-9 text-right">
                {t('suppliers.col.actions')}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {suppliers.map((s) => (
              <TableRow key={s.supplier_id}>
                <TableCell className="px-2 py-1.5">
                  <span className="block font-medium">{s.name}</span>
                  {s.contact_person && (
                    <span className="block text-[12px] text-ink-2">{s.contact_person}</span>
                  )}
                </TableCell>
                <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">
                  {tradeNames(s.trades).join(', ') || '—'}
                </TableCell>
                <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">{ortLabel(s)}</TableCell>
                <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">
                  {kontaktLabel(s)}
                </TableCell>
                <TableCell className="data-number px-2 py-1.5 font-mono text-[12px]">
                  {s.uid_number ?? '—'}
                </TableCell>
                <TableCell className="px-2 py-1.5">
                  {s.active === false ? (
                    <span className="inline-flex items-center gap-1 rounded-sm border border-rule px-1.5 py-0.5 text-xs font-medium text-ink-2">
                      <CircleSlash className="size-3.5 shrink-0" aria-hidden />
                      {t('suppliers.inactive')}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-sm bg-ok-bg px-1.5 py-0.5 text-xs font-medium text-ok">
                      <CircleCheck className="size-3.5 shrink-0" aria-hidden />
                      {t('suppliers.col.active')}
                    </span>
                  )}
                </TableCell>
                <TableCell className="px-2 py-1.5">
                  <div className="flex justify-end gap-1">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-ink-2 hover:text-ink"
                      onClick={() => setDialog({ mode: 'edit', supplier: s })}
                    >
                      <Pencil aria-hidden /> {t('suppliers.dir.edit')}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-ko hover:bg-ko-bg hover:text-ko"
                      onClick={() => setDeleteTarget(s)}
                    >
                      <Trash2 aria-hidden /> {t('suppliers.dir.delete')}
                    </Button>
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : null}

      <SupplierFormDialog
        mode={dialog?.mode ?? 'create'}
        supplier={dialog?.mode === 'edit' ? dialog.supplier : null}
        open={dialog !== null}
        onOpenChange={(open) => {
          if (!open) setDialog(null);
        }}
        onSaved={handleSaved}
      />

      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deleting) setDeleteTarget(null);
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="font-display text-lg">
              {t('suppliers.dir.deleteTitle')}
            </DialogTitle>
            <DialogDescription>
              {t('suppliers.dir.deleteBody').replace('{name}', deleteTarget?.name ?? '')}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" disabled={deleting} onClick={() => setDeleteTarget(null)}>
              {t('common.cancel')}
            </Button>
            <Button variant="destructive" disabled={deleting} onClick={() => void handleDelete()}>
              {deleting ? t('suppliers.dir.deleting') : t('suppliers.dir.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

function UnavailableAlert({
  message,
  detail,
  onRetry,
}: {
  message: string;
  detail: string | null;
  onRetry?: () => void;
}) {
  return (
    <Alert variant="destructive">
      <AlertTriangle className="size-4" aria-hidden />
      <AlertTitle>{message}</AlertTitle>
      <AlertDescription>
        {message === SUPPLIER_UNAVAILABLE_TITLE && (
          <span className="block">{SUPPLIER_UNAVAILABLE_NOTE}</span>
        )}
        {detail && <span className="mt-1.5 block font-mono text-[12px] break-all">{detail}</span>}
        {onRetry && (
          <Button variant="outline" size="sm" className="mt-2" onClick={onRetry}>
            {t('common.retry')}
          </Button>
        )}
      </AlertDescription>
    </Alert>
  );
}
