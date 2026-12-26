import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { AlertTriangle } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { createSupplier, updateSupplier } from '@/api';
import type { SupplierInput } from '@/api/types';
import type { Supplier } from '@/types/contracts';
import { t } from '@/lib/i18n';
import { normalizeTrade, TRADE_OPTIONS } from './trades';
import { supplierApiError } from './unavailable';

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/;
const UID_RE = /^ATU\d{8}$/;
const COUNTRY_RE = /^[A-Z]{2}$/;

interface SupplierFormDialogProps {
  mode: 'create' | 'edit';
  supplier: Supplier | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved: (message: string) => void;
}

interface FormState {
  name: string;
  email: string;
  contact_person: string;
  phone: string;
  uid_number: string;
  firmenbuchnummer: string;
  trades: string[];
  postal_code: string;
  city: string;
  country: string;
  languages: string;
  active: boolean;
  notes: string;
}

const EMPTY_FORM: FormState = {
  name: '',
  email: '',
  contact_person: '',
  phone: '',
  uid_number: '',
  firmenbuchnummer: '',
  trades: [],
  postal_code: '',
  city: '',
  country: 'AT',
  languages: 'de',
  active: true,
  notes: '',
};

function formFromSupplier(s: Supplier): FormState {
  return {
    name: s.name,
    email: s.email ?? '',
    contact_person: s.contact_person ?? '',
    phone: s.phone ?? '',
    uid_number: s.uid_number ?? '',
    firmenbuchnummer: s.firmenbuchnummer ?? '',
    trades: (s.trades ?? []).map(
      (t) => TRADE_OPTIONS.find((o) => normalizeTrade(o.value) === normalizeTrade(t))?.value ?? t,
    ),
    postal_code: s.postal_code ?? '',
    city: s.city ?? '',
    country: s.country ?? 'AT',
    languages: (s.languages ?? []).join(', '),
    active: s.active !== false,
    notes: s.notes ?? '',
  };
}

type FieldErrors = Partial<Record<keyof FormState, string>>;

function validate(f: FormState): FieldErrors {
  const errors: FieldErrors = {};
  if (!f.name.trim()) errors.name = t('suppliers.form.err.name');
  if (f.email.trim() && !EMAIL_RE.test(f.email.trim())) {
    errors.email = t('suppliers.form.err.email');
  }
  const uid = f.uid_number.trim().toUpperCase().replace(/\s+/g, '');
  if (uid && !UID_RE.test(uid)) {
    errors.uid_number = t('suppliers.form.err.uid');
  }
  if (!COUNTRY_RE.test(f.country.trim().toUpperCase())) {
    errors.country = t('suppliers.form.err.country');
  }
  return errors;
}

function toInput(f: FormState): SupplierInput {
  const languages = Array.from(
    new Set(
      f.languages
        .split(',')
        .map((l) => l.trim().toLowerCase())
        .filter(Boolean),
    ),
  );
  return {
    name: f.name.trim(),
    email: f.email.trim() || null,
    contact_person: f.contact_person.trim() || null,
    phone: f.phone.trim() || null,
    uid_number: f.uid_number.trim().toUpperCase().replace(/\s+/g, '') || null,
    firmenbuchnummer: f.firmenbuchnummer.trim() || null,
    trades: f.trades,
    postal_code: f.postal_code.trim() || null,
    city: f.city.trim() || null,
    country: f.country.trim().toUpperCase(),
    languages: languages.length > 0 ? languages : ['de'],
    active: f.active,
    notes: f.notes.trim() || null,
  };
}

/**
 * Create/edit dialog for one supplier record. Wired to the [GAP] supplier
 * CRUD client: with no backend endpoint the save fails with a 404 ApiError
 * and the dialog renders the honest "noch nicht verfügbar" state.
 */
export function SupplierFormDialog({
  mode,
  supplier,
  open,
  onOpenChange,
  onSaved,
}: SupplierFormDialogProps) {
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [apiError, setApiError] = useState<{ message: string; detail: string | null } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setForm(mode === 'edit' && supplier ? formFromSupplier(supplier) : EMPTY_FORM);
    setFieldErrors({});
    setApiError(null);
    setSaving(false);
  }, [open, mode, supplier]);

  function setField<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((f) => ({ ...f, [key]: value }));
  }

  function toggleTrade(value: string, checked: boolean) {
    setForm((f) => ({
      ...f,
      trades: checked
        ? Array.from(new Set([...f.trades, value]))
        : f.trades.filter((t) => t !== value),
    }));
  }

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const errors = validate(form);
    setFieldErrors(errors);
    if (Object.keys(errors).length > 0) return;
    setSaving(true);
    setApiError(null);
    try {
      const input = toInput(form);
      if (mode === 'create') await createSupplier(input);
      else if (supplier) await updateSupplier(supplier.supplier_id, input);
      onSaved(mode === 'create' ? t('suppliers.dir.created') : t('suppliers.dir.saved'));
    } catch (err) {
      setApiError(supplierApiError(err));
    } finally {
      setSaving(false);
    }
  }

  const isSelected = (value: string) =>
    form.trades.some((t) => normalizeTrade(t) === normalizeTrade(value));

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!saving) onOpenChange(next);
      }}
    >
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="font-display text-lg">
            {mode === 'create' ? t('suppliers.dir.new') : t('suppliers.form.titleEdit')}
          </DialogTitle>
          <DialogDescription>{t('suppliers.form.requiredNote')}</DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} noValidate className="grid gap-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <FormField
                id="supplier-name"
                label={t('suppliers.col.name')}
                required
                error={fieldErrors.name}
              >
                <Input
                  id="supplier-name"
                  value={form.name}
                  onChange={(e) => setField('name', e.target.value)}
                  aria-invalid={Boolean(fieldErrors.name)}
                  autoFocus
                />
              </FormField>
            </div>

            <FormField
              id="supplier-email"
              label={t('suppliers.form.label.email')}
              error={fieldErrors.email}
            >
              <Input
                id="supplier-email"
                type="email"
                placeholder="name@firma.example.com"
                value={form.email}
                onChange={(e) => setField('email', e.target.value)}
                aria-invalid={Boolean(fieldErrors.email)}
              />
            </FormField>

            <FormField id="supplier-contact-person" label={t('suppliers.form.label.contactPerson')}>
              <Input
                id="supplier-contact-person"
                value={form.contact_person}
                onChange={(e) => setField('contact_person', e.target.value)}
              />
            </FormField>

            <FormField id="supplier-phone" label={t('suppliers.form.label.phone')}>
              <Input
                id="supplier-phone"
                value={form.phone}
                onChange={(e) => setField('phone', e.target.value)}
              />
            </FormField>

            <FormField
              id="supplier-uid"
              label={t('suppliers.col.uid')}
              error={fieldErrors.uid_number}
              hint={t('suppliers.form.hint.uid')}
            >
              <Input
                id="supplier-uid"
                placeholder="ATU12345678"
                value={form.uid_number}
                onChange={(e) => setField('uid_number', e.target.value)}
                aria-invalid={Boolean(fieldErrors.uid_number)}
              />
            </FormField>

            <FormField id="supplier-fbnr" label={t('suppliers.form.label.fbn')}>
              <Input
                id="supplier-fbnr"
                placeholder="FN 123456a"
                value={form.firmenbuchnummer}
                onChange={(e) => setField('firmenbuchnummer', e.target.value)}
              />
            </FormField>

            <FormField
              id="supplier-country"
              label={t('suppliers.form.label.country')}
              error={fieldErrors.country}
              hint={t('suppliers.form.hint.country')}
            >
              <Input
                id="supplier-country"
                maxLength={2}
                value={form.country}
                onChange={(e) => setField('country', e.target.value)}
                aria-invalid={Boolean(fieldErrors.country)}
              />
            </FormField>

            <FormField id="supplier-postal-code" label={t('suppliers.form.label.postalCode')}>
              <Input
                id="supplier-postal-code"
                maxLength={10}
                value={form.postal_code}
                onChange={(e) => setField('postal_code', e.target.value)}
              />
            </FormField>

            <FormField id="supplier-city" label={t('suppliers.col.location')}>
              <Input
                id="supplier-city"
                value={form.city}
                onChange={(e) => setField('city', e.target.value)}
              />
            </FormField>

            <FormField
              id="supplier-languages"
              label={t('suppliers.form.label.languages')}
              hint={t('suppliers.form.hint.languages')}
            >
              <Input
                id="supplier-languages"
                value={form.languages}
                onChange={(e) => setField('languages', e.target.value)}
              />
            </FormField>

            <div className="grid content-end gap-1.5">
              <div className="flex h-9 items-center gap-2 rounded-md border border-rule px-3">
                <Checkbox
                  id="supplier-active"
                  checked={form.active}
                  onCheckedChange={(c) => setField('active', c === true)}
                />
                <Label htmlFor="supplier-active" className="text-[13px] font-normal">
                  {t('suppliers.form.label.active')}
                </Label>
              </div>
            </div>
          </div>

          <div className="grid gap-2">
            <Label className="text-[13px]">{t('suppliers.col.trades')}</Label>
            <div className="grid gap-x-4 gap-y-1.5 sm:grid-cols-3">
              {TRADE_OPTIONS.map((o) => (
                <Label key={o.value} className="flex items-center gap-2 text-[13px] font-normal">
                  <Checkbox
                    checked={isSelected(o.value)}
                    onCheckedChange={(c) => toggleTrade(o.value, c === true)}
                  />
                  {o.label}
                </Label>
              ))}
            </div>
          </div>

          <div className="grid gap-2">
            <Label htmlFor="supplier-notes" className="text-[13px]">
              {t('suppliers.form.label.notes')}
            </Label>
            <Textarea
              id="supplier-notes"
              rows={3}
              value={form.notes}
              onChange={(e) => setField('notes', e.target.value)}
            />
          </div>

          {apiError && (
            <Alert variant="destructive">
              <AlertTriangle className="size-4" aria-hidden />
              <AlertTitle>{apiError.message}</AlertTitle>
              {apiError.detail && (
                <AlertDescription className="font-mono text-[12px] break-all">
                  {apiError.detail}
                </AlertDescription>
              )}
            </Alert>
          )}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={saving}
              onClick={() => onOpenChange(false)}
            >
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={saving}>
              {saving
                ? t('suppliers.form.saving')
                : mode === 'create'
                  ? t('suppliers.form.submitCreate')
                  : t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function FormField({
  id,
  label,
  required,
  error,
  hint,
  children,
}: {
  id: string;
  label: string;
  required?: boolean;
  error?: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id} className="text-[13px]">
        {label}
        {required && <span className="text-ko"> *</span>}
      </Label>
      {children}
      {hint && <p className="text-[11px] text-ink-3">{hint}</p>}
      {error && <p className="text-[11px] text-ko">{error}</p>}
    </div>
  );
}
