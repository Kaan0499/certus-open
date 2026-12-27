import '@testing-library/jest-dom/vitest';
import { afterEach, beforeAll } from 'vitest';
import { cleanup } from '@testing-library/react';

// German is the canonical locale; jsdom reports an English browser.
window.localStorage.setItem('certus.locale', 'de');

beforeAll(() => {
  // jsdom implements no layout: screens with scroll anchors (PagedRows)
  // call Element.scrollIntoView on mount, which would otherwise throw.
  Element.prototype.scrollIntoView = () => {};
  // jsdom has no matchMedia: reduced-motion checks (guide tour, steppers)
  // read it on mount. Default to no-preference.
  if (!window.matchMedia) {
    window.matchMedia = ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia;
  }
});

afterEach(() => {
  cleanup();
});
