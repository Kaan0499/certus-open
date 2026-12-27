import { afterEach, describe, expect, it, vi } from 'vitest';

async function load(stored: string | null, browser: string) {
  vi.resetModules();
  if (stored) window.localStorage.setItem('certus.locale', stored);
  else window.localStorage.removeItem('certus.locale');
  vi.spyOn(window.navigator, 'language', 'get').mockReturnValue(browser);
  return import('@/lib/i18n');
}

describe('language choice', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.setItem('certus.locale', 'de');
  });

  it('follows the browser on the first visit', async () => {
    expect((await load(null, 'de-AT')).getLocale()).toBe('de');
    expect((await load(null, 'en-US')).getLocale()).toBe('en');
    expect((await load(null, 'es-ES')).getLocale()).toBe('en');
  });

  it('prefers the saved choice', async () => {
    const i18n = await load('de', 'en-US');
    expect(i18n.getLocale()).toBe('de');
    expect(i18n.lt('Hallo', 'Hello')).toBe('Hallo');
  });

  it('uses the English text for every other language', async () => {
    expect((await load('en', 'de-AT')).lt('Hallo', 'Hello')).toBe('Hello');
    expect((await load('fr', 'de-AT')).lt('Hallo', 'Hello')).toBe('Hello');
  });
});
