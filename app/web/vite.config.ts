import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const srcDir = path.dirname(fileURLToPath(import.meta.url));

// Cross-origin isolation headers (mirrored in nginx.conf for production).
// COEP is `credentialless`, not `require-corp`: src/ loads zero external
// resources today (fonts/assets ship via bundled @fontsource/tailwind npm
// packages), but `credentialless` keeps anticipated future cross-origin
// embeds (e.g. OSINT screenshots/maps) loading without CORP headers on them.
export const securityHeaders: Record<string, string> = {
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Embedder-Policy': 'credentialless',
};

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(srcDir, './src'),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/react-dom') || id.includes('node_modules/react/')) {
            return 'react-vendor';
          }
          if (
            id.includes('node_modules/react-router') ||
            id.includes('node_modules/use-sync-external-store')
          ) {
            return 'router';
          }
          if (id.includes('node_modules/@radix-ui')) {
            return 'radix';
          }
          if (id.includes('node_modules/lucide-react')) {
            return 'icons';
          }
        },
      },
    },
  },
  server: {
    headers: securityHeaders,
    proxy: {
      '/api/v1': {
        target: process.env.CERTUS_API_URL ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
});
