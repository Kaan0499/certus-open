import { describe, expect, it, vi } from 'vitest';
import viteConfig, { securityHeaders } from '../vite.config';

// vite.config.ts pulls in vite (and esbuild) at import time, and esbuild's
// module init breaks under the jsdom environment's TextEncoder. The test
// only inspects the config object, so stub the plugin/identity imports —
// the real vite.config.ts module body still executes and is asserted below.
vi.mock('vite', () => ({ defineConfig: (config: unknown) => config }));
vi.mock('@vitejs/plugin-react', () => ({ default: () => ({ name: 'react-stub' }) }));
vi.mock('@tailwindcss/vite', () => ({ default: () => ({ name: 'tailwindcss-stub' }) }));

describe('security headers (COOP/COEP)', () => {
  it('exports the cross-origin isolation headers', () => {
    expect(securityHeaders['Cross-Origin-Opener-Policy']).toBe('same-origin');
    expect(['credentialless', 'require-corp']).toContain(
      securityHeaders['Cross-Origin-Embedder-Policy'],
    );
  });

  it('wires the headers into the dev server config', () => {
    expect(viteConfig.server?.headers).toBe(securityHeaders);
  });
});
