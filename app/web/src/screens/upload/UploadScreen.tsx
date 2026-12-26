import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { CircleAlert, CircleCheck, Loader2, Upload } from 'lucide-react';
import {
  fetchOrgPricingPreferences,
  seedVaultFromAtlas,
  ApiError,
  type QuotaErrorBody,
} from '@/api';
import { usePipeline } from '@/state/PipelineContext';
import { useDemoMode } from '@/hooks/useDemoMode';
import { t, type DeKey } from '@/lib/i18n';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { Select } from '@/components/ui/select';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { ErrorBanner, type BannerMessage } from '@/screens/pipeline/ErrorBanner';
import { formatCount } from '@/screens/pipeline/format';
import { cn } from '@/lib/utils';
import { ACCEPTED_EXTENSIONS, detectImportFormat } from '@/screens/upload/importFormats';

const MAX_FILE_BYTES = 50 * 1024 * 1024;
const ATLAS_REGIONS = ['DE', 'AT', 'BY'] as const;
type AtlasRegion = (typeof ATLAS_REGIONS)[number];
const DEFAULT_ATLAS_SOURCE = 'EXAMPLE';
const SEED_ATLAS_STORAGE_KEY = 'certus.upload.seedAtlas';

/** Persisted seed preference — mirrors the pricing screen's localStorage pattern. */
function readSeedAtlasPref(): boolean {
  try {
    return window.localStorage.getItem(SEED_ATLAS_STORAGE_KEY) === '1';
  } catch {
    return false; // localStorage unavailable — toggle defaults OFF
  }
}

/**
 * "LV hochladen" — the intake screen. One .ONLV (ÖNORM A 2063) or GAEB
 * tender file (.xml, .gaeb, .x31, .x83, .x86, .d83, .d86) reaches the pipeline here.
 * The extension picks the endpoint: .onlv → POST /tenders/upload,
 * GAEB → POST /tenders/import. Parsed by the backend; the parsed summary
 * is shown from the pipeline context. Uploading a new file replaces the
 * current tender and its pipeline.
 */
export function UploadScreen() {
  const navigate = useNavigate();
  const { demo } = useDemoMode();
  const { tender, working, error, errorDetail, upload, importTender } = usePipeline();
  const [dragging, setDragging] = useState(false);
  const [localError, setLocalError] = useState<BannerMessage | null>(null);
  const [quota, setQuota] = useState<QuotaErrorBody | null>(null);
  const [detectedFormat, setDetectedFormat] = useState<'ONLV' | 'GAEB' | null>(null);
  const [region, setRegion] = useState<AtlasRegion>('DE');
  const [seedAtlas, setSeedAtlas] = useState(readSeedAtlasPref);
  const [seedStatus, setSeedStatus] = useState<{ tone: 'ok' | 'error'; message: string } | null>(
    null,
  );
  const inputRef = useRef<HTMLInputElement>(null);

  // Atlas region defaults to the org's pricing preference — best-effort, never
  // blocks the intake (no preferences / offline backend → region stays 'DE').
  useEffect(() => {
    let cancelled = false;
    fetchOrgPricingPreferences()
      .then((prefs) => {
        if (cancelled) return;
        const pref = prefs.default_pricing_region;
        if (pref && (ATLAS_REGIONS as readonly string[]).includes(pref)) {
          setRegion(pref as AtlasRegion);
        }
      })
      .catch(() => {
        // Ignore — the region keeps its 'DE' default.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const toggleSeedAtlas = (checked: boolean) => {
    setSeedAtlas(checked);
    try {
      window.localStorage.setItem(SEED_ATLAS_STORAGE_KEY, checked ? '1' : '0');
    } catch {
      // localStorage unavailable — keep the choice in memory only.
    }
  };

  /** Fire-and-forget vault seeding from the example atlas — never blocks navigation. */
  const seedFromAtlas = () => {
    seedVaultFromAtlas({ atlas_source: DEFAULT_ATLAS_SOURCE, region })
      .then((result) => {
        setSeedStatus({
          tone: 'ok',
          message: t('vault.seedAtlasDone')
            .replace('{seeded}', formatCount(result.seeded))
            .replace('{skipped}', formatCount(result.skipped_existing)),
        });
      })
      .catch(() => {
        setSeedStatus({ tone: 'error', message: t('vault.seedAtlasFailed') });
      });
  };

  const openPicker = () => {
    if (!working) inputRef.current?.click();
  };

  /** Reset the upgrade state and let the user pick (or drop) a file again. */
  const retryAfterQuota = () => {
    setQuota(null);
    openPicker();
  };

  const handleFile = async (file: File | null | undefined) => {
    if (!file || working) return;
    if (tender && !window.confirm(t('upload.replace.confirm'))) return;
    if (file.size > MAX_FILE_BYTES) {
      setLocalError({
        message: t('upload.errorSize').replace('{mb}', (file.size / 1024 / 1024).toFixed(0)),
        detail: t('upload.errorSizeDetail'),
      });
      return;
    }
    const format = detectImportFormat(file.name);
    if (format === null) {
      setLocalError({
        message: t('upload.errorFormats'),
        detail: file.name,
      });
      return;
    }
    setLocalError(null);
    setQuota(null);
    setDetectedFormat(format === 'onlv' ? 'ONLV' : 'GAEB');
    try {
      const result = format === 'onlv' ? await upload(file) : await importTender(file);
      if (result) {
        if (seedAtlas) seedFromAtlas();
        // Demo-Modus: "one click, one result" — straight into the prefill
        // pricing after the upload. Real tenants keep the pipeline overview.
        navigate(demo ? '/pricing' : '/pipeline');
      }
    } catch (err) {
      // The 402 quota gate reaches the screen as ApiError.quota and replaces
      // the generic error state with the Tarif-Upgrade panel below. All other
      // failures never reject here: the pipeline context surfaces them via
      // its own error state (ErrorBanner).
      if (err instanceof ApiError && err.quota) setQuota(err.quota);
    }
  };

  const hasError = Boolean(localError?.message ?? error);

  return (
    <div className="mx-auto grid w-full max-w-3xl gap-6">
      <header className="grid gap-1">
        <h1 className="font-display text-xl font-semibold text-ink">{t('upload.title')}</h1>
        <p className="text-sm text-ink-2">{t('upload.subtitle')}</p>
      </header>

      {quota ? (
        <Alert variant="warning" data-testid="upload-quota" className="bg-warn-bg text-warn">
          <CircleAlert className="size-4" aria-hidden />
          <AlertTitle className="font-display font-semibold">{t('upload.quota.title')}</AlertTitle>
          <AlertDescription className="grid gap-1 text-ink-2">
            <span>
              {t('upload.quota.body')
                .replace('{plan}', quota.plan)
                .replace('{limit}', formatCount(quota.limit))}
            </span>
          </AlertDescription>
          <AlertDescription className="mt-2 flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={() => navigate('/billing')}>
              {t('upload.quota.cta')}
            </Button>
            <Button variant="outline" size="sm" onClick={retryAfterQuota}>
              {t('common.retry')}
            </Button>
          </AlertDescription>
        </Alert>
      ) : (
        <ErrorBanner
          message={localError?.message ?? error}
          detail={localError?.detail ?? errorDetail}
          onRetry={hasError ? openPicker : undefined}
        />
      )}

      <Card
        data-testid="drop-zone"
        className="rounded-xl border-rule bg-surface p-2.5 shadow-card"
        onDragOver={(e) => {
          e.preventDefault();
          if (!working) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void handleFile(e.dataTransfer.files?.[0]);
        }}
        onClick={openPicker}
      >
        <input
          ref={inputRef}
          id="onlv-file-input"
          type="file"
          accept={ACCEPTED_EXTENSIONS.join(',')}
          className="sr-only"
          data-testid="onlv-file-input"
          aria-label={t('upload.dropzone.cta')}
          aria-describedby="upload-hint"
          onChange={(e) => {
            void handleFile(e.target.files?.[0]);
            e.target.value = '';
          }}
        />
        <div
          className={cn(
            'flex cursor-pointer select-none flex-col items-center justify-center gap-3 rounded-lg border border-dashed px-6 py-12 text-center outline-none transition-colors focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2',
            dragging ? 'border-brand bg-brand-bg' : 'border-rule-strong',
            working && 'cursor-wait opacity-60',
          )}
        >
          {working ? (
            <Loader2 className="size-6 animate-spin text-brand" aria-hidden />
          ) : (
            <Upload className={cn('size-6', dragging ? 'text-brand' : 'text-ink-3')} aria-hidden />
          )}
          <p className="font-display text-lg font-semibold text-ink">
            {working
              ? t('upload.working')
              : dragging
                ? t('upload.dropzone.dragover')
                : t('upload.dropzone.idle')}
          </p>
          {detectedFormat && (
            <Badge variant="outline" title={t('upload.formatDetected')} data-testid="format-badge">
              {detectedFormat}
            </Badge>
          )}
          {!working && !dragging && (
            <Button
              variant="outline"
              className="h-[44px] px-5"
              onClick={(e) => {
                e.stopPropagation();
                openPicker();
              }}
            >
              {t('upload.dropzone.cta')}
            </Button>
          )}
          {!dragging && (
            <p id="upload-hint" className="font-mono text-xs text-ink-3">
              {t('upload.hintFormats')}
            </p>
          )}
          {!dragging && <p className="text-xs text-ink-3">{t('upload.working.hint')}</p>}
        </div>
      </Card>

      <Card data-testid="upload-options" className="border-rule bg-surface shadow-card">
        <CardHeader className="gap-1 px-4 py-3">
          <CardTitle className="font-display text-[13px] font-semibold text-ink">
            {t('upload.options')}
          </CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 px-4 pb-4 sm:grid-cols-2">
          <div className="grid gap-1.5">
            <Label htmlFor="upload-region" className="text-[11px] text-ink-2">
              {t('upload.region')}
            </Label>
            <Select
              id="upload-region"
              data-testid="upload-region"
              value={region}
              onChange={(e) => setRegion(e.target.value as AtlasRegion)}
            >
              {ATLAS_REGIONS.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </Select>
          </div>
          <div className="grid content-start gap-1.5">
            <div className="flex items-center gap-2">
              <Checkbox
                id="upload-seed-atlas"
                data-testid="upload-seed-atlas"
                checked={seedAtlas}
                onCheckedChange={(checked) => toggleSeedAtlas(checked === true)}
              />
              <Label htmlFor="upload-seed-atlas" className="text-[13px] font-normal text-ink">
                {t('upload.seedAtlas')}
              </Label>
            </div>
            <p className="text-xs text-ink-3">{t('upload.seedAtlasHint')}</p>
            {seedStatus && (
              <p
                data-testid="seed-atlas-status"
                className={cn('text-xs', seedStatus.tone === 'ok' ? 'text-ok' : 'text-destructive')}
              >
                {seedStatus.message}
              </p>
            )}
          </div>
        </CardContent>
      </Card>

      {!tender && (
        <section aria-labelledby="upload-steps-title" className="grid gap-3">
          <h2 id="upload-steps-title" className="font-display text-[13px] font-semibold text-ink">
            {t('upload.steps.title')}
          </h2>
          <ol className="grid divide-y divide-rule sm:grid-cols-3 sm:divide-x sm:divide-y-0">
            <UploadStep
              index={1}
              titleKey="upload.steps.upload.title"
              bodyKey="upload.steps.upload.body"
            />
            <UploadStep
              index={2}
              titleKey="upload.steps.pipeline.title"
              bodyKey="upload.steps.pipeline.body"
            />
            <UploadStep
              index={3}
              titleKey="upload.steps.review.title"
              bodyKey="upload.steps.review.body"
            />
          </ol>
        </section>
      )}

      {tender && (
        <Card data-testid="loaded-tender" className="border-rule bg-surface shadow-card">
          <CardHeader className="gap-1 px-4 py-3">
            <CardTitle className="flex items-center gap-1.5 font-display text-[13px] font-semibold text-ink">
              <CircleCheck className="size-3.5 shrink-0 text-ok" aria-hidden />
              {t('upload.loaded.title')}
            </CardTitle>
            <CardDescription className="text-xs text-ink-2">
              {t('upload.loaded.hint')}
            </CardDescription>
          </CardHeader>
          <CardContent className="px-0">
            <dl className="grid grid-cols-1 gap-px bg-rule sm:grid-cols-2">
              <SummaryRow label={t('upload.field.title')}>{tender.title}</SummaryRow>
              <SummaryRow label={t('upload.field.auftraggeber')}>
                {tender.auftraggeber ?? t('common.none')}
              </SummaryRow>
              <SummaryRow label={t('upload.field.source')} mono>
                {tender.source_document_id}
              </SummaryRow>
              <SummaryRow label={t('upload.field.positions')} mono>
                {formatCount(tender.position_count)}
              </SummaryRow>
              <SummaryRow label={t('upload.field.packages')} mono>
                {formatCount(tender.trade_package_count)}
              </SummaryRow>
              <SummaryRow label={t('upload.field.onlvVersion')} mono>
                {tender.onlv_version ?? t('common.none')}
              </SummaryRow>
              <SummaryRow label={t('upload.field.priceStatus')}>
                <Badge variant={tender.price_status === 'PRICED' ? 'success' : 'outline'}>
                  {tender.price_status === 'PRICED'
                    ? t('home.stage.priced')
                    : t('home.stage.unpriced')}
                </Badge>
              </SummaryRow>
            </dl>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

/** One numbered step of the "So läuft es ab" strip; the number is the real sequence. */
function UploadStep({
  index,
  titleKey,
  bodyKey,
}: {
  index: number;
  titleKey: DeKey;
  bodyKey: DeKey;
}) {
  return (
    <li className="py-3 sm:px-5 sm:py-0 sm:first:pl-0 sm:last:pr-0">
      <div className="flex items-baseline gap-2">
        <span className="data-number w-4 shrink-0 text-right text-ink-3" aria-hidden>
          {index}
        </span>
        <span className="text-[13px] font-medium text-ink">{t(titleKey)}</span>
      </div>
      <p className="mt-1 pl-6 text-xs text-ink-3">{t(bodyKey)}</p>
    </li>
  );
}

function SummaryRow({
  label,
  mono = false,
  children,
}: {
  label: string;
  mono?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="bg-surface px-4 py-2.5">
      <dt className="mb-1 text-xs text-ink-2">{label}</dt>
      <dd className={cn('min-w-0 text-[13px] text-ink', mono && 'data-number break-all')}>
        {children}
      </dd>
    </div>
  );
}
