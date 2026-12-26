import { useCallback, useEffect, useState } from 'react';
import { Check, Loader2, X } from 'lucide-react';
import {
  fetchPositionComments,
  postPositionComment,
  postPositionOverride,
  deletePositionOverride,
  type PositionCommentOut,
} from '@/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { formatTs, parseAustrianPrice } from '@/lib/format';
import { germanError, t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import type { PricedPosition } from '@/types/contracts';
import { ErrorBanner } from './ReviewShared';

/**
 * Per-position review detail (pilot): the LV langtext, the manual price
 * override and the position comment thread. Rendered as the expand row of a
 * ledger row; one open at a time. Every write goes through the backend, then
 * the review bundle is re-fetched by the caller.
 */

/** Transient feedback note (same shape as the pricing screen's FeedbackNote). */
interface Note {
  tone: 'ok' | 'error';
  message: string;
  detail: string | null;
}

export function PositionDetail({
  position,
  langtext,
  tenderId,
  showOverride,
  onRefreshed,
}: {
  position: PricedPosition;
  langtext: string | null | undefined;
  tenderId: string;
  /** True when the position needs review or is already manually priced. */
  showOverride: boolean;
  /** Re-fetch of the review bundle (the context's refresh). */
  onRefreshed: () => Promise<void>;
}) {
  return (
    <div
      className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]"
      data-testid={`position-detail-${position.position_number}`}
    >
      <div className="grid min-w-0 content-start gap-4">
        <LangtextBlock text={langtext} />
        {showOverride && (
          <OverrideControl position={position} tenderId={tenderId} onRefreshed={onRefreshed} />
        )}
      </div>
      <CommentsThread tenderId={tenderId} positionNumber={position.position_number} />
    </div>
  );
}

/* ---------------------------------------------------------------------- */
/* Langtext: the long LV position description                              */
/* ---------------------------------------------------------------------- */

function LangtextBlock({ text }: { text: string | null | undefined }) {
  return (
    <section className="grid gap-1.5" data-testid="langtext-block">
      <h4 className="text-xs font-medium text-ink-2">{t('review.detail.langtext')}</h4>
      {text ? (
        <p className="max-w-[65ch] text-[13px] leading-relaxed whitespace-pre-wrap text-ink">
          {text}
        </p>
      ) : (
        <p className="text-[13px] text-ink-3">{t('review.detail.langtextEmpty')}</p>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------------- */
/* Override: the manual price control                                      */
/* ---------------------------------------------------------------------- */

function OverrideControl({
  position,
  tenderId,
  onRefreshed,
}: {
  position: PricedPosition;
  tenderId: string;
  onRefreshed: () => Promise<void>;
}) {
  const manualActive = position.origin === 'manual' && position.reviewed_by != null;
  const [price, setPrice] = useState('');
  const [note, setNote] = useState('');
  const [invalid, setInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<Note | null>(null);

  const reset = () => {
    setPrice('');
    setNote('');
    setInvalid(false);
  };

  const submit = async () => {
    const parsed = parseAustrianPrice(price);
    if (parsed == null || parsed <= 0) {
      setInvalid(true);
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const res = await postPositionOverride(tenderId, position.position_number, {
        unit_price: parsed,
        note: note.trim() === '' ? undefined : note.trim(),
      });
      await onRefreshed();
      reset();
      const also = res.applied.filter((nr) => nr !== position.position_number);
      setFeedback({
        tone: 'ok',
        message: t('review.override.success'),
        detail:
          also.length > 0
            ? t('review.override.appliedAlso').replace('{nrs}', also.join(' · '))
            : null,
      });
    } catch (err) {
      setFeedback(mapError(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      await deletePositionOverride(tenderId, position.position_number);
      await onRefreshed();
      setFeedback({ tone: 'ok', message: t('review.override.removed'), detail: null });
    } catch (err) {
      setFeedback(mapError(err));
    } finally {
      setBusy(false);
    }
  };

  const priceId = `override-price-${position.position_number}`;
  const noteId = `override-note-${position.position_number}`;

  return (
    <section className="grid gap-2.5" data-testid="override-section">
      <h4 className="text-xs font-medium text-ink-2">{t('review.override.title')}</h4>

      {manualActive && (
        <div
          className="flex flex-wrap items-center gap-x-2.5 gap-y-1 rounded-md border border-rule bg-surface px-2.5 py-2"
          data-testid="override-active"
        >
          <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
            {t('origin.manual')}
          </Badge>
          <span className="text-[12px] text-ink-2">
            {t('review.override.reviewedBy')}{' '}
            <span className="font-medium text-ink">{position.reviewed_by}</span>
          </span>
          {position.notes && (
            <span className="max-w-[60ch] text-[12px] text-ink-2">{position.notes}</span>
          )}
          <Button
            variant="outline"
            size="sm"
            className="ml-auto"
            onClick={() => void remove()}
            disabled={busy}
            data-testid="override-remove"
          >
            <X aria-hidden />
            {t('review.override.remove')}
          </Button>
        </div>
      )}

      <div className="grid max-w-md gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor={priceId} className="text-xs text-ink-2">
            {t('review.override.priceLabel')}
          </Label>
          <Input
            id={priceId}
            data-testid="override-price"
            type="text"
            inputMode="decimal"
            autoComplete="off"
            value={price}
            placeholder={t('review.override.pricePlaceholder')}
            aria-invalid={invalid}
            aria-label={t('review.override.priceLabel')}
            className="h-8 w-40 font-mono text-[12px]"
            disabled={busy}
            onChange={(e) => {
              setPrice(e.target.value);
              setInvalid(false);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void submit();
            }}
          />
          {invalid && (
            <p role="alert" className="text-[11px] text-ko">
              {t('review.override.invalid')}
            </p>
          )}
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor={noteId} className="text-xs text-ink-2">
            {t('review.override.noteLabel')}
          </Label>
          <Input
            id={noteId}
            data-testid="override-note"
            type="text"
            value={note}
            placeholder={t('review.override.notePlaceholder')}
            className="h-8"
            disabled={busy}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            onClick={() => void submit()}
            disabled={busy}
            data-testid="override-submit"
          >
            {busy ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden />
            ) : (
              <Check aria-hidden />
            )}
            {t('review.override.submit')}
          </Button>
        </div>
      </div>

      {feedback && (
        <p
          role="status"
          data-testid="override-feedback"
          className={cn('grid gap-0.5 text-[12px]', feedback.tone === 'ok' ? 'text-ok' : 'text-ko')}
        >
          <span className="font-medium">{feedback.message}</span>
          {feedback.detail && <span className="font-mono text-[11px]">{feedback.detail}</span>}
        </p>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------------- */
/* Comments: the per-position thread                                        */
/* ---------------------------------------------------------------------- */

function CommentsThread({
  tenderId,
  positionNumber,
}: {
  tenderId: string;
  positionNumber: string;
}) {
  const [comments, setComments] = useState<PositionCommentOut[] | null>(null);
  const [loadError, setLoadError] = useState<Note | null>(null);
  const [draft, setDraft] = useState('');
  const [emptyError, setEmptyError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [postError, setPostError] = useState<Note | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const res = await fetchPositionComments(tenderId, positionNumber);
      setComments(res.comments);
    } catch (err) {
      setLoadError(mapError(err, t('review.comments.errorTitle')));
    }
  }, [tenderId, positionNumber]);

  useEffect(() => {
    void load();
  }, [load]);

  const submit = async () => {
    const body = draft.trim();
    if (body === '') {
      setEmptyError(true);
      return;
    }
    setBusy(true);
    setPostError(null);
    setEmptyError(false);
    try {
      const res = await postPositionComment(tenderId, positionNumber, { body });
      setComments((prev) => [
        ...(prev ?? []),
        {
          id: res.comment_id,
          position_number: positionNumber,
          body,
          author: res.author,
          created_at: res.created_at,
        },
      ]);
      setDraft('');
    } catch (err) {
      setPostError(mapError(err, t('review.comments.postErrorTitle')));
    } finally {
      setBusy(false);
    }
  };

  const inputId = `comment-input-${positionNumber}`;

  return (
    <section className="grid min-w-0 content-start gap-2.5" data-testid="comments-section">
      <h4 className="text-xs font-medium text-ink-2">{t('review.comments.title')}</h4>

      {loadError ? (
        <ErrorBanner
          message={loadError.message}
          detail={loadError.detail}
          onRetry={() => void load()}
        />
      ) : comments == null ? (
        <div
          className="grid gap-1.5"
          aria-busy="true"
          aria-label={t('review.comments.loadingAria')}
          data-testid="comments-loading"
        >
          {Array.from({ length: 2 }, (_, i) => (
            <div key={i} className="grid gap-1 py-1">
              <div className="h-2.5 w-32 animate-pulse rounded-sm bg-muted" />
              <div className="h-3 w-full animate-pulse rounded-sm bg-muted" />
            </div>
          ))}
        </div>
      ) : comments.length === 0 ? (
        <p className="text-[13px] text-ink-3" data-testid="comments-empty">
          {t('review.comments.empty')}
        </p>
      ) : (
        <ul className="grid" data-testid="comments-list">
          {comments.map((c) => (
            <li
              key={c.id}
              className="grid gap-0.5 border-b border-rule py-1.5 last:border-b-0"
              data-testid="comment-row"
            >
              <span className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-[12px] font-medium text-ink">{c.author}</span>
                <span className="data-number text-[11px] text-ink-3">{formatTs(c.created_at)}</span>
              </span>
              <p className="text-[13px] whitespace-pre-wrap text-ink-2">{c.body}</p>
            </li>
          ))}
        </ul>
      )}

      <div className="grid gap-1.5">
        <Label htmlFor={inputId} className="text-xs text-ink-2">
          {t('review.comments.inputLabel')}
        </Label>
        <Textarea
          id={inputId}
          data-testid="comment-input"
          value={draft}
          placeholder={t('review.comments.inputPlaceholder')}
          className="min-h-14 text-[13px]"
          maxLength={2000}
          disabled={busy}
          aria-invalid={emptyError}
          onChange={(e) => {
            setDraft(e.target.value);
            setEmptyError(false);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void submit();
          }}
        />
        {emptyError && (
          <p role="alert" className="text-[11px] text-ko">
            {t('review.comments.emptyError')}
          </p>
        )}
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={() => void submit()}
            disabled={busy}
            data-testid="comment-submit"
          >
            {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            {t('review.comments.submit')}
          </Button>
        </div>
        {postError && (
          <p role="alert" data-testid="comment-error" className="grid gap-0.5 text-[12px] text-ko">
            <span className="font-medium">{postError.message}</span>
            {postError.detail && <span className="font-mono text-[11px]">{postError.detail}</span>}
          </p>
        )}
      </div>
    </section>
  );
}

/** Map any error to a localized note: the caller's specific German message
 *  (or germanError's status line) plus the raw server detail. */
function mapError(err: unknown, fallback?: string): Note {
  const { message, detail } = germanError(err);
  return { tone: 'error', message: fallback ?? message, detail };
}
