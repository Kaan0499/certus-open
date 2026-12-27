/**
 * Certus UI i18n — WS-5 string freeze.
 *
 * German (Austrian, `de`) is CANONICAL; EN/FR/IT are complete translations
 * maintained in `@/i18n/locales/*.json`. The SAME files feed the backend
 * translator (`core/i18n.py`), so UI strings, backend error messages and
 * email templates share one catalogue per release.
 *
 * A CI gate (`scripts/check_string_freeze.py` + tests/test_i18n_freeze.py)
 * asserts: identical key sets across locales, no English leakage into `de`,
 * and byte-level freeze per release manifest.
 */

import deJson from '@/i18n/locales/de.json';
import enJson from '@/i18n/locales/en.json';
import frJson from '@/i18n/locales/fr.json';
import itJson from '@/i18n/locales/it.json';

export const de = deJson;
export const en = enJson;
export const fr = frJson;
export const it = itJson;

export type DeKey = keyof typeof deJson;

export type Locale = 'de' | 'en' | 'fr' | 'it';

const CATALOGUES: Record<Locale, Record<string, string>> = {
  de: deJson as unknown as Record<string, string>,
  en: enJson as unknown as Record<string, string>,
  fr: frJson as unknown as Record<string, string>,
  it: itJson as unknown as Record<string, string>,
};

const STORAGE_KEY = 'certus.locale';

function initialLocale(): Locale {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY) as Locale | null;
    if (stored && stored in CATALOGUES) return stored;
  } catch {
    // SSR / test environment without localStorage — default below.
  }
  // First visit: follow the browser. German browsers get German, everyone else English.
  const browser = typeof navigator === 'undefined' ? 'de' : navigator.language;
  return browser.toLowerCase().startsWith('de') ? 'de' : 'en';
}

let current: Locale = initialLocale();

export function getLocale(): Locale {
  return current;
}

export function setLocale(locale: Locale): void {
  if (!(locale in CATALOGUES)) return;
  current = locale;
  try {
    window.localStorage.setItem(STORAGE_KEY, locale);
  } catch {
    // ignore persistence failures (private mode)
  }
}

export function availableLocales(): Locale[] {
  return Object.keys(CATALOGUES) as Locale[];
}

/** Translate a frozen key in the ACTIVE locale. */
export function t(key: DeKey): string {
  const table = CATALOGUES[current];
  return table[key as string] ?? deJson[key];
}

/**
 * Inline German/English pair for copy that is not in the frozen catalogues
 * (stage names, guide, demo chrome). Locales without their own text get English.
 */
export function lt(deText: string, enText: string): string {
  return current === 'de' ? deText : enText;
}

/** Translate a key in an EXPLICIT locale. */
export function tIn(locale: Locale, key: DeKey): string {
  const table = CATALOGUES[locale];
  return table[key as string] ?? deJson[key];
}

/**
 * Map an unknown error to localized user-facing copy. The backend `detail`
 * string is appended verbatim (mono) so the message stays precise.
 */
export function germanError(err: unknown): { message: string; detail: string | null } {
  if (err instanceof Error && 'status' in err) {
    const status = (err as unknown as { status: number }).status;
    const detail =
      err.message && err.message !== (err as unknown as { statusText?: string }).statusText
        ? err.message
        : null;
    // client.ts maps fetch timeouts to ApiError(0, 'timeout'); the frozen
    // catalogues have no timeout key, so the string lives here (de canonical).
    if (status === 0 && err.message === 'timeout') {
      return {
        message: lt(
          'Der Certus-Server hat nicht rechtzeitig geantwortet.',
          'The Certus server did not answer in time.',
        ),
        detail: null,
      };
    }
    switch (status) {
      case 409:
        return { message: t('error.409'), detail };
      case 403:
        return { message: t('error.403'), detail };
      case 404:
        return { message: t('error.404'), detail };
      case 503:
        return { message: t('error.503'), detail };
      default:
        return { message: t('error.unexpected'), detail: detail ?? null };
    }
  }
  if (err instanceof TypeError && /fetch/i.test(err.message)) {
    return { message: t('error.network'), detail: null };
  }
  return { message: t('error.unexpected'), detail: err instanceof Error ? err.message : null };
}
